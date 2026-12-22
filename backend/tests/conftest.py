"""API tests run the real app (uvicorn in a thread) against a real, empty Postgres database.

Set TEST_DATABASE_URL (see .env.example). The database is wiped at the start of the run."""
import os
import socket
import threading
import time
from pathlib import Path

import httpx
import psycopg
import pytest
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

# The test environment must be in place before any test module imports `app`, because
# app.config reads its settings once at import time. Without a TEST_DATABASE_URL the app is
# pointed at an unreachable address, so a unit test can never touch a real database.
_TEST_DB = os.environ.get("TEST_DATABASE_URL")
os.environ.update({
    "DATABASE_URL": _TEST_DB or "postgresql://unused:unused@127.0.0.1:1/unused",
    "JWT_SECRET": "test-secret-test-secret-test-secret-123456",
    "AUTO_SIM": "false",
    "ADMIN_EMAIL": "admin@krikbuzz.test",
    "ADMIN_PASSWORD": "Admin#12345",
    "FAN_EMAIL": "fan@krikbuzz.test",
    "FAN_PASSWORD": "Fan#12345",
})


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def base_url():
    if not _TEST_DB:
        pytest.skip("TEST_DATABASE_URL is not set")

    with psycopg.connect(_TEST_DB, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")

    import uvicorn
    from app.main import app

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 15
    while not server.started:
        if time.time() > deadline:
            raise RuntimeError("test server did not start")
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture(scope="session")
def client(base_url):
    with httpx.Client(base_url=base_url, timeout=20) as c:
        yield c


@pytest.fixture(scope="session")
def login(client):
    def _login(email: str, password: str) -> str:
        r = client.post("/api/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200, r.text
        return r.json()["token"]
    return _login


@pytest.fixture(scope="session")
def admin_token(login):
    return login("admin@krikbuzz.test", "Admin#12345")


@pytest.fixture(scope="session")
def fan_token(login):
    return login("fan@krikbuzz.test", "Fan#12345")


def bearer(token: str) -> dict:
    return {"authorization": f"Bearer {token}"}
