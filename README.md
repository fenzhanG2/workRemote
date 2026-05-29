# workRemote

Share a **Claude Code CLI** (or any terminal) session over the web, and drive it
from your phone or another laptop's browser **from anywhere** — it prints a
public `https://` URL automatically. The session is **live and shared**: you can
watch the running session, type new prompts, and have multiple devices connected
at once.

## Quick start

```powershell
# from this folder
.\share.ps1
```

On first run this installs the Python deps and, for Dev Tunnels, signs you in
once (`devtunnel user login` opens your browser). Then it launches `claude` and
prints something like:

```
    local : http://localhost:7799/?token=AbC123...
    LAN   : http://10.0.0.65:7799/?token=AbC123...

  >> PUBLIC URL (open from anywhere):
     https://abc123-7799.usw2.devtunnels.ms/?token=AbC123...
```

Open the **PUBLIC URL** on your phone or laptop from anywhere — coffee shop,
cellular, another office. The `token` is the access key; share the full URL
(including `?token=...`) and keep it private.

> Prefer to run it directly: `python server.py` (assumes you've already run
> `devtunnel user login`). No-login public URL: `--tunnel cloudflare`.
> LAN-only: `--tunnel none`.

### One-time Dev Tunnels sign-in

```powershell
devtunnel user login      # opens a browser; sign in with your Microsoft account
```

`.\share.ps1` does this for you automatically if you're not signed in yet.

## Usage

```powershell
python server.py                       # share `claude` via Dev Tunnels on 7799
python server.py --port 8080           # custom port
python server.py --tunnel cloudflare   # no-login public URL instead
python server.py --tunnel none         # LAN only, no public URL
python server.py --cmd cmd             # share a plain Windows shell instead
python server.py --cmd pwsh            # share PowerShell
python server.py --no-token            # drop token auth (trusted LAN only)
python server.py -- claude --model opus   # pass args to claude after `--`
```

## On the phone

- The terminal is fully interactive — tap to focus and type.
- A row of helper keys (Esc, Tab, arrows, Enter, Ctrl-C) sits at the bottom on
  touch devices for things phone keyboards lack.
- If the connection drops (screen lock, network change) it reconnects
  automatically and replays the session.
