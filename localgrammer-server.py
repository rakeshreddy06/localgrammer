#!/usr/bin/env python3
"""On-demand lifecycle manager for localgrammer's llama-server.

Automatically starts llama-server on first request and cleanly stops it
after IDLE_TIMEOUT_SECONDS (default 15 minutes) of inactivity to save
RAM and battery on laptops.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HOST = os.environ.get("LOCALGRAMMER_HOST", "127.0.0.1")
PORT = int(os.environ.get("LOCALGRAMMER_PORT", "8089"))
MODEL_PATH = Path(
    os.environ.get(
        "LOCALGRAMMER_MODEL_PATH",
        str(Path.home() / "Models" / "localgrammer-gemma-v2-Q4_K_M.gguf"),
    )
)
LLAMA_SERVER = os.environ.get(
    "LOCALGRAMMER_LLAMA_SERVER",
    str(Path.home() / ".local" / "bin" / "llama-server"),
)
THREADS = int(os.environ.get("LOCALGRAMMER_THREADS", "8"))
CTX_SIZE = int(os.environ.get("LOCALGRAMMER_CTX", "2048"))
IDLE_TIMEOUT_SECONDS = int(os.environ.get("LOCALGRAMMER_IDLE_SECONDS", str(15 * 60)))

STATE_DIR = Path.home() / ".local" / "state" / "localgrammer"
PID_FILE = STATE_DIR / "llama-server.pid"
WATCHDOG_PID_FILE = STATE_DIR / "watchdog.pid"
LAST_USED_FILE = STATE_DIR / "last_used.ts"
SERVER_LOG = STATE_DIR / "llama-server.log"


def ensure_state_dir() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)


def touch_last_used() -> None:
    ensure_state_dir()
    LAST_USED_FILE.write_text(f"{time.time():.3f}\n", encoding="utf-8")


def read_last_used() -> float:
    try:
        return float(LAST_USED_FILE.read_text(encoding="utf-8").strip())
    except Exception:
        return 0.0


def is_healthy(timeout: float = 1.0) -> bool:
    for path in ("/health", "/v1/models", "/api/tags"):
        try:
            req = urllib.request.Request(f"http://{HOST}:{PORT}{path}", method="GET")
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if 200 <= resp.status < 300:
                    return True
        except Exception:
            continue
    return False


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def read_pid(path: Path) -> int:
    try:
        return int(path.read_text(encoding="utf-8").strip())
    except Exception:
        return 0


def stop_server() -> bool:
    stopped = False
    srv_pid = read_pid(PID_FILE)
    if pid_alive(srv_pid):
        try:
            os.kill(srv_pid, signal.SIGTERM)
            for _ in range(20):
                if not pid_alive(srv_pid):
                    break
                time.sleep(0.1)
            if pid_alive(srv_pid):
                os.kill(srv_pid, signal.SIGKILL)
            stopped = True
        except OSError:
            pass
    PID_FILE.unlink(missing_ok=True)

    wd_pid = read_pid(WATCHDOG_PID_FILE)
    if wd_pid != os.getpid() and pid_alive(wd_pid):
        try:
            os.kill(wd_pid, signal.SIGTERM)
        except OSError:
            pass
    if wd_pid != os.getpid():
        WATCHDOG_PID_FILE.unlink(missing_ok=True)
    return stopped


def start_watchdog() -> None:
    wd_pid = read_pid(WATCHDOG_PID_FILE)
    if pid_alive(wd_pid):
        return
    ensure_state_dir()
    proc = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "--watchdog"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
    )
    WATCHDOG_PID_FILE.write_text(f"{proc.pid}\n", encoding="utf-8")


def run_watchdog() -> int:
    ensure_state_dir()
    WATCHDOG_PID_FILE.write_text(f"{os.getpid()}\n", encoding="utf-8")
    try:
        while True:
            time.sleep(30)
            srv_pid = read_pid(PID_FILE)
            if srv_pid <= 0 or not pid_alive(srv_pid):
                if not is_healthy(timeout=1.0):
                    break
            idle_for = time.time() - read_last_used()
            if idle_for >= IDLE_TIMEOUT_SECONDS:
                stop_server()
                break
    finally:
        if read_pid(WATCHDOG_PID_FILE) == os.getpid():
            WATCHDOG_PID_FILE.unlink(missing_ok=True)
    return 0


def ensure_started(wait_seconds: float = 20.0) -> tuple[bool, str]:
    touch_last_used()
    if is_healthy(timeout=0.8):
        if pid_alive(read_pid(PID_FILE)):
            start_watchdog()
        return True, "already_running"

    if not Path(LLAMA_SERVER).exists():
        return False, f"llama-server not found at {LLAMA_SERVER}"
    if not MODEL_PATH.exists():
        return False, f"Model not found at {MODEL_PATH}"

    ensure_state_dir()
    with open(SERVER_LOG, "ab") as logf:
        proc = subprocess.Popen(
            [
                LLAMA_SERVER,
                "-m", str(MODEL_PATH),
                "--host", HOST,
                "--port", str(PORT),
                "-c", str(CTX_SIZE),
                "-t", str(THREADS),
                "--cache-prompt",
                "--log-disable",
            ],
            stdin=subprocess.DEVNULL,
            stdout=logf,
            stderr=logf,
            start_new_session=True,
            close_fds=True,
        )
    PID_FILE.write_text(f"{proc.pid}\n", encoding="utf-8")
    touch_last_used()

    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        if not pid_alive(proc.pid):
            PID_FILE.unlink(missing_ok=True)
            return False, f"llama-server exited early (see {SERVER_LOG})"
        if is_healthy(timeout=0.5):
            start_watchdog()
            return True, "started"
        time.sleep(0.15)
    return False, f"llama-server did not become healthy within {wait_seconds:.0f}s"


def status_dict() -> dict:
    online = is_healthy(timeout=0.8)
    srv_pid = read_pid(PID_FILE)
    wd_pid = read_pid(WATCHDOG_PID_FILE)
    last_used = read_last_used()
    idle_s = round(time.time() - last_used, 1) if last_used > 0 else None
    return {
        "online": online,
        "managed": pid_alive(srv_pid),
        "serverPid": srv_pid if pid_alive(srv_pid) else None,
        "watchdogRunning": pid_alive(wd_pid),
        "idleSeconds": idle_s,
        "idleTimeoutSeconds": IDLE_TIMEOUT_SECONDS,
        "model": str(MODEL_PATH),
        "port": PORT,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="localgrammer on-demand llama-server manager")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--ensure", action="store_true", help="Start server if offline and refresh idle timer")
    group.add_argument("--stop", action="store_true", help="Stop managed server and watchdog")
    group.add_argument("--status", action="store_true", help="Print server status JSON")
    group.add_argument("--touch", action="store_true", help="Refresh last-used timestamp")
    group.add_argument("--watchdog", action="store_true", help="Internal idle shutdown loop")
    args = parser.parse_args()

    if args.watchdog:
        return run_watchdog()
    if args.touch:
        touch_last_used()
        print(json.dumps({"ok": True}))
        return 0
    if args.stop:
        stopped = stop_server()
        print(json.dumps({"ok": True, "stopped": stopped}))
        return 0
    if args.status:
        print(json.dumps(status_dict()))
        return 0
    ok, msg = ensure_started()
    print(json.dumps({"ok": ok, "message": msg, **status_dict()}))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
