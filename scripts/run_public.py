"""Run the app with a public HTTPS tunnel so Instagram can fetch media files from your local media library.

    uv run python scripts/run_public.py              # Cloudflare quick tunnel + app on :8000
    uv run python scripts/run_public.py --reload     # same, with auto-reload while developing
    uv run python scripts/run_public.py --url https://my-tunnel.example.com   # bring your own tunnel

What it does:
  1. starts ``cloudflared tunnel --url http://127.0.0.1:<port>`` (a free, account-less "quick tunnel"),
  2. reads the random ``https://<name>.trycloudflare.com`` address it prints,
  3. starts the app with ``PUBLIC_BASE_URL`` set to that address (a real env var, so it beats ``.env``).

Only ``/media-files/*`` is reachable through the tunnel: the app's remote-access guard returns 404 for
everything else, because the console has no login. Open the console locally at http://127.0.0.1:<port>.
The quick-tunnel address changes on every run, so it is never written to ``.env``.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TUNNEL_URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def find_cloudflared() -> str | None:
    """Locate cloudflared on PATH or in the usual Windows install locations."""
    found = shutil.which("cloudflared")
    if found:
        return found
    candidates = [
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "cloudflared.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "cloudflared" / "cloudflared.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "cloudflared" / "cloudflared.exe",
    ]
    return next((str(p) for p in candidates if p.is_file()), None)


def start_quick_tunnel(cloudflared: str, port: int, timeout: float = 60.0) -> tuple[subprocess.Popen[str], str]:
    """Start a quick tunnel and return (process, public URL). cloudflared logs the URL on stderr."""
    proc = subprocess.Popen(
        [cloudflared, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    found: list[str] = []
    ready = threading.Event()
    log_tail: list[str] = []

    def _drain() -> None:  # keep reading so the pipe never fills up and blocks cloudflared
        assert proc.stderr is not None
        for line in proc.stderr:
            log_tail.append(line.rstrip())
            del log_tail[:-20]
            if not found and (m := TUNNEL_URL_RE.search(line)):
                found.append(m.group(0))
                ready.set()

    threading.Thread(target=_drain, daemon=True).start()
    if not ready.wait(timeout) or proc.poll() is not None:
        proc.terminate()
        tail = "\n".join(log_tail[-10:])
        raise RuntimeError(f"cloudflared did not report a tunnel URL within {timeout:.0f}s.\n{tail}")
    return proc, found[0]


def main() -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to cp1252; never crash on output
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true", help="auto-reload the app on code changes")
    parser.add_argument("--url", default="", help="use an existing public HTTPS URL instead of starting cloudflared")
    args = parser.parse_args()

    tunnel: subprocess.Popen[str] | None = None
    public = args.url.strip().rstrip("/")
    if public:
        if not public.startswith("https://"):
            print("--url must be an https:// address (Instagram only fetches over HTTPS).", file=sys.stderr)
            return 2
    else:
        cloudflared = find_cloudflared()
        if cloudflared is None:
            print(
                "cloudflared is not installed. Install it, then run this again:\n"
                "  Windows:  winget install --id Cloudflare.cloudflared\n"
                "  macOS:    brew install cloudflared\n"
                "  Linux:    https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/\n"
                "Or pass --url with a tunnel you already run (ngrok, a named Cloudflare tunnel, ...).",
                file=sys.stderr,
            )
            return 1
        print("Starting Cloudflare quick tunnel...", flush=True)
        try:
            tunnel, public = start_quick_tunnel(cloudflared, args.port)
        except RuntimeError as exc:
            print(exc, file=sys.stderr)
            return 1

    env = {**os.environ, "PUBLIC_BASE_URL": public}
    cmd = [sys.executable, "-m", "uvicorn", "app.web.main:app", "--host", "127.0.0.1", "--port", str(args.port)]
    if args.reload:
        cmd.append("--reload")
    app = subprocess.Popen(cmd, cwd=PROJECT_ROOT, env=env)

    def _stop(*_: object) -> None:
        for proc in (app, tunnel):
            if proc is not None and proc.poll() is None:
                proc.terminate()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    bar = "-" * 72
    try:
        print(
            f"\n{bar}\n"
            f"  Console (local only):  http://127.0.0.1:{args.port}\n"
            f"  PUBLIC_BASE_URL:       {public}\n"
            f"  Public access:         {public}/media-files/*  (everything else returns 404)\n"
            f"  Check it:              Settings -> Test public URL\n"
            f"  Stop:                  Ctrl+C\n"
            f"{bar}\n",
            flush=True,
        )
        while app.poll() is None:
            if tunnel is not None and tunnel.poll() is not None:
                print("The tunnel stopped; shutting the app down.", file=sys.stderr)
                break
            time.sleep(0.5)
    finally:
        _stop()
        for proc in (app, tunnel):
            if proc is not None:
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
    return app.returncode or 0


if __name__ == "__main__":
    raise SystemExit(main())
