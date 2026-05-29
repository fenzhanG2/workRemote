"""
workRemote — share a Claude Code (or any) terminal session over the web.

Launches a command (default: claude) inside a Windows pseudo-console (ConPTY)
and bridges its I/O to one or more browsers over a WebSocket. Open the printed
URL on your phone/laptop to read the live session and type into it. Multiple
devices can connect at once and share the same session.

Usage:
    python server.py                 # share `claude`
    python server.py --port 7799     # custom port
    python server.py --cmd cmd       # share a plain shell instead
    python server.py -- claude --foo # pass args after `--` to the command
"""

import argparse
import asyncio
import os
import re
import secrets
import shutil
import socket
import sys
import threading
import urllib.request
from pathlib import Path

from aiohttp import web, WSMsgType
from winpty import PtyProcess

HERE = Path(__file__).resolve().parent
STATIC_DIR = HERE / "static"
# Cap the replay buffer so a long-running session does not grow unbounded.
MAX_BUFFER_CHARS = 256 * 1024
# Single-binary tunnel client; downloaded once if not already present.
CLOUDFLARED_URL = (
    "https://github.com/cloudflare/cloudflared/releases/latest/download/"
    "cloudflared-windows-amd64.exe"
)
TRYCF_RE = re.compile(rb"https://[a-z0-9-]+\.trycloudflare\.com")


class Hub:
    """Fan-out of PTY output to all connected browser clients, with replay."""

    def __init__(self) -> None:
        self._buffer: list[str] = []
        self._buffer_len = 0
        self._clients: set[asyncio.Queue[str]] = set()

    def attach(self) -> asyncio.Queue[str]:
        """Register a new client and prime it with the current scrollback."""
        q: asyncio.Queue[str] = asyncio.Queue()
        if self._buffer:
            q.put_nowait("".join(self._buffer))
        self._clients.add(q)
        return q

    def detach(self, q: asyncio.Queue[str]) -> None:
        self._clients.discard(q)

    def broadcast(self, data: str) -> None:
        """Called from the event loop with fresh PTY output."""
        self._buffer.append(data)
        self._buffer_len += len(data)
        while self._buffer_len > MAX_BUFFER_CHARS and len(self._buffer) > 1:
            self._buffer_len -= len(self._buffer.pop(0))
        for q in self._clients:
            q.put_nowait(data)


def pty_reader(proc: PtyProcess, loop: asyncio.AbstractEventLoop, hub: Hub) -> None:
    """Blocking thread: pump PTY output into the hub via the event loop."""
    while True:
        try:
            data = proc.read(16384)
        except EOFError:
            break
        except Exception:
            break
        if not data:
            continue
        loop.call_soon_threadsafe(hub.broadcast, data)
    loop.call_soon_threadsafe(hub.broadcast, "\r\n\x1b[33m[session ended]\x1b[0m\r\n")


def ensure_cloudflared() -> str | None:
    """Return a path to cloudflared, downloading the binary once if needed."""
    local = HERE / "cloudflared.exe"
    if local.exists():
        return str(local)
    found = shutil.which("cloudflared")
    if found:
        return found
    try:
        print("  downloading cloudflared (one-time, ~50 MB)...", flush=True)
        urllib.request.urlretrieve(CLOUDFLARED_URL, local)
        return str(local)
    except Exception as exc:  # network blocked, etc.
        print(f"  could not download cloudflared: {exc}", flush=True)
        return None


def find_devtunnel() -> str | None:
    """Locate the Microsoft Dev Tunnels CLI (PATH or winget install location)."""
    found = shutil.which("devtunnel")
    if found:
        return found
    cand = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "devtunnel.exe"
    return str(cand) if cand.exists() else None


def announce(url: str, token_q: str) -> None:
    print("\n" + "=" * 64, flush=True)
    print("  >> PUBLIC URL (open from anywhere):", flush=True)
    print(f"     {url}{token_q}", flush=True)
    print("=" * 64 + "\n", flush=True)


async def run_tunnel(state: dict, kind: str, port: int, token_q: str) -> None:
    """Dispatch to the chosen tunnel backend and print the public URL."""
    if kind == "devtunnel":
        await run_devtunnel(state, port, token_q)
    else:
        await run_cloudflare(state, port, token_q)


async def run_devtunnel(state: dict, port: int, token_q: str) -> None:
    """Start a Microsoft Dev Tunnel (traffic stays on *.devtunnels.ms)."""
    exe = find_devtunnel()
    if not exe:
        print("  devtunnel not found. Install:  winget install Microsoft.devtunnel", flush=True)
        print("  ...or use Cloudflare instead:  python server.py --tunnel cloudflare\n", flush=True)
        return
    proc = await asyncio.create_subprocess_exec(
        exe, "host", "-p", str(port), "--allow-anonymous",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    state["tunnel_proc"] = proc
    dt_re = re.compile(rb"https://[a-z0-9.-]+\.devtunnels\.ms[^\s,]*")
    auth_markers = (b"not logged in", b"unauthorized", b"not permitted", b"login")
    announced = False
    auth_hinted = False
    while True:
        line = await proc.stdout.readline()
        if not line:
            break
        low = line.lower()
        if not auth_hinted and any(m in low for m in auth_markers):
            auth_hinted = True
            print("  Dev Tunnels needs a one-time sign-in. Run this once:", flush=True)
            print("      devtunnel user login", flush=True)
            print("  (or skip login entirely:  python server.py --tunnel cloudflare)\n", flush=True)
        if not announced and b"Connect via browser" in line:
            urls = dt_re.findall(line)
            # Prefer the port-qualified URL (it forwards straight to our port).
            pick = next((u for u in urls if f"-{port}.".encode() in u), urls[0] if urls else None)
            if pick:
                announced = True
                announce(pick.decode(), token_q)
    if not announced and not auth_hinted:
        print("  Dev Tunnel did not start. Try:  devtunnel user login", flush=True)
        print("  (or:  python server.py --tunnel cloudflare)\n", flush=True)


async def run_cloudflare(state: dict, port: int, token_q: str) -> None:
    """Start a Cloudflare quick tunnel (no account needed) and print the URL."""
    loop = asyncio.get_running_loop()
    exe = await loop.run_in_executor(None, ensure_cloudflared)
    if not exe:
        print("  tunnel disabled — falling back to LAN URLs only.\n", flush=True)
        return
    proc = await asyncio.create_subprocess_exec(
        exe, "tunnel", "--url", f"http://localhost:{port}",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )
    state["tunnel_proc"] = proc
    announced = False
    while True:
        line = await proc.stdout.readline()
        if not line:
            break
        if not announced:
            m = TRYCF_RE.search(line)
            if m:
                announced = True
                announce(m.group(0).decode(), token_q)


async def handle_index(request: web.Request) -> web.Response:
    return web.FileResponse(STATIC_DIR / "index.html")


async def handle_ws(request: web.Request) -> web.WebSocketResponse:
    app = request.app
    if app["token"] and request.query.get("token") != app["token"]:
        return web.Response(status=403, text="bad token")

    ws = web.WebSocketResponse(heartbeat=30)
    await ws.prepare(request)

    proc: PtyProcess = app["proc"]
    hub: Hub = app["hub"]
    q = hub.attach()

    async def pump_out() -> None:
        # Drain the per-client queue to the socket, preserving order.
        try:
            while True:
                data = await q.get()
                await ws.send_str(data)
        except (ConnectionResetError, asyncio.CancelledError):
            pass

    out_task = asyncio.create_task(pump_out())
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue
            data = msg.data
            # Resize frames are a tiny JSON-ish control message; everything
            # else is raw keystrokes to feed to the PTY.
            if data.startswith("\x00resize:"):
                try:
                    _, dims = data.split(":", 1)
                    cols, rows = (int(x) for x in dims.split(","))
                    proc.setwinsize(rows, cols)
                except (ValueError, Exception):
                    pass
            else:
                try:
                    proc.write(data)
                except Exception:
                    break
    finally:
        out_task.cancel()
        hub.detach(q)
    return ws


def local_ips() -> list[str]:
    ips = set()
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith(("127.", "169.254.")):
                ips.add(ip)
    except OSError:
        pass
    return sorted(ips)


def main() -> int:
    parser = argparse.ArgumentParser(description="Share a terminal session over the web.")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", 7799)))
    parser.add_argument("--host", default="0.0.0.0", help="bind address (default: all interfaces)")
    parser.add_argument("--cmd", default="claude", help="command to run (default: claude)")
    parser.add_argument("--no-token", action="store_true", help="disable token auth (LAN-trusted only)")
    parser.add_argument("--tunnel", choices=["devtunnel", "cloudflare", "none"], default="devtunnel",
                        help="public endpoint backend (default: devtunnel = Microsoft Dev Tunnels)")
    parser.add_argument("rest", nargs=argparse.REMAINDER, help="args passed to the command (after --)")
    args = parser.parse_args()

    exe = shutil.which(args.cmd) or args.cmd
    cmd = [exe] + [a for a in args.rest if a != "--"]

    proc = PtyProcess.spawn(cmd, dimensions=(30, 100))

    app = web.Application()
    app["proc"] = proc
    app["hub"] = Hub()
    app["token"] = "" if args.no_token else secrets.token_urlsafe(16)
    app.router.add_get("/", handle_index)
    app.router.add_get("/ws", handle_ws)
    app.router.add_static("/static", STATIC_DIR)

    token_q = "" if args.no_token else f"/?token={app['token']}"
    state: dict = {}

    async def on_startup(app: web.Application) -> None:
        loop = asyncio.get_running_loop()
        t = threading.Thread(target=pty_reader, args=(proc, loop, app["hub"]), daemon=True)
        t.start()
        if args.tunnel != "none":
            state["tunnel_task"] = asyncio.create_task(
                run_tunnel(state, args.tunnel, args.port, token_q))

    async def on_cleanup(app: web.Application) -> None:
        tp = state.get("tunnel_proc")
        if tp and tp.returncode is None:
            try:
                tp.terminate()
            except Exception:
                pass
        try:
            if proc.isalive():
                proc.terminate(force=True)
        except Exception:
            pass

    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)

    print("=" * 64)
    print(f"  Sharing `{' '.join(cmd)}`")
    print("=" * 64)
    print(f"    local : http://localhost:{args.port}{token_q}")
    for ip in local_ips():
        print(f"    LAN   : http://{ip}:{args.port}{token_q}")
    print("=" * 64)
    if args.tunnel == "none":
        print("  (public tunnel disabled — LAN access only)")
    elif args.tunnel == "devtunnel":
        print("  Creating public URL via Microsoft Dev Tunnels... (a few seconds)")
    else:
        print("  Creating public URL via Cloudflare tunnel... (a few seconds)")
    print("  Press Ctrl+C here to stop sharing.")

    try:
        web.run_app(app, host=args.host, port=args.port, print=None)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
