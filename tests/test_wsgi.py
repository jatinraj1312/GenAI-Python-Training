"""Use the deployment's actual entry point, not Flask's development server."""

import json
import os
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

import pytest


@pytest.mark.skipif(sys.platform == "win32", reason="Gunicorn needs Unix; exercised by the Render build")
def test_gunicorn_startup(tmp_path):
    root = Path(__file__).resolve().parents[1]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {**os.environ, "PATH":str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"],
           "HOST":"127.0.0.1", "PORT":str(port), "APP_ENV":"production",
           "SECRET_KEY":secrets.token_hex(32), "ACCESS_PASSWORD":"", "JOB_ROOT":str(tmp_path)}
    with subprocess.Popen(["gunicorn", "--config",
                           "gunicorn.conf.py", "run:app"], cwd=root, env=env) as server:
        try:
            for _ in range(100):
                assert server.poll() is None, "Gunicorn exited before readiness"
                try:
                    with urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1) as response:
                        assert json.load(response) == {"status":"ok"}
                        return
                except URLError:
                    time.sleep(.1)
            pytest.fail("Gunicorn was not ready in time")
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()
