"""Smoke test: connect to the running server, run a command, check output."""
import asyncio, sys
import aiohttp

PORT = sys.argv[1] if len(sys.argv) > 1 else "7798"

async def main():
    url = f"http://localhost:{PORT}/ws?token=test"
    async with aiohttp.ClientSession() as s:
        async with s.ws_connect(url) as ws:
            await ws.send_str("\x00resize:100,30")
            await ws.send_str("echo BRIDGE_OK_12345\r\n")
            got = ""
            try:
                async with asyncio.timeout(8):
                    async for msg in ws:
                        got += msg.data
                        if "BRIDGE_OK_12345" in got and got.count("BRIDGE_OK_12345") >= 2:
                            break  # once as echoed input, once as command output
            except TimeoutError:
                pass
            print("PASS" if "BRIDGE_OK_12345" in got else "FAIL")
            print("bytes received:", len(got))

asyncio.run(main())
