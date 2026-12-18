"""scripts/dev_reload.py with a tiny stand-in app, so nothing touches the real API, queue or database."""
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "dev_reload.py"
APP = '''
import time
from fastapi import FastAPI
app = FastAPI()
@app.get("/version")
def version(): return "{0}"
@app.get("/slow")
def slow():
    time.sleep(6)
    return "{0}"
'''


def test_api_reloads_waits_for_running_work_and_survives_broken_code(tmp_path: Path) -> None:
    main = tmp_path / "app" / "main.py"
    main.parent.mkdir()
    (main.parent / "__init__.py").touch()
    main.write_text(APP.format("v1"))
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    def get(path: str) -> str | None:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=15) as response:
                return response.read().decode().strip('"')
        except OSError:
            return None

    def wait_for(expected: str) -> bool:
        deadline = time.time() + 40
        while time.time() < deadline:
            if get("/version") == expected:
                return True
            time.sleep(0.3)
        return False

    output = tmp_path / "output.txt"
    with output.open("w") as out:
        process = subprocess.Popen(
            [sys.executable, str(SCRIPT), "api", "--port", str(port)], cwd=tmp_path, stdout=out, stderr=out
        )
    try:
        assert wait_for("v1"), output.read_text()

        slow: list[str | None] = []
        request = threading.Thread(target=lambda: slow.append(get("/slow")))
        request.start()
        time.sleep(0.5)
        main.write_text(APP.format("v2"))
        assert wait_for("v2"), output.read_text()
        request.join()
        assert slow == ["v1"]  # the request that was running got its answer

        main.write_text("this is not python")
        deadline = time.time() + 30
        while "old version keeps running" not in output.read_text() and time.time() < deadline:
            time.sleep(0.3)
        assert "old version keeps running" in output.read_text()
        assert get("/version") == "v2"

        main.write_text(APP.format("v3"))
        assert wait_for("v3"), output.read_text()
    finally:
        if os.name == "nt":  # the venv's python.exe starts the real one, so end the whole tree
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
        else:
            subprocess.run(["pkill", "-P", str(process.pid)])
            process.kill()
        process.wait()
