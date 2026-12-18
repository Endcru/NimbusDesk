"""Держит uvicorn дочерним процессом, чтобы оценку можно было перезапустить без остановки контейнера."""

import signal
import subprocess
import sys
import time
from pathlib import Path

FLAG = Path("/tmp/nimbus-restart")
GENERATION = Path("/tmp/nimbus-generation")


def start():
    return subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "nimbus.api.agent:app", "--host", "0.0.0.0", "--port", "8000"]
    )


def stop(proc):
    proc.send_signal(signal.SIGTERM)
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5)


def main():
    generation = 0
    GENERATION.write_text(str(generation), encoding="utf-8")
    proc = start()
    try:
        while True:
            if FLAG.exists():
                FLAG.unlink()
                stop(proc)
                proc = start()
                generation += 1
                GENERATION.write_text(str(generation), encoding="utf-8")
            if proc.poll() is not None:
                raise SystemExit(proc.returncode or 1)
            time.sleep(0.2)
    finally:
        if proc.poll() is None:
            stop(proc)


if __name__ == "__main__":
    main()
