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


@pytest.fixture(scope="session")
def sql(base_url):
    """Run a query against the test database directly: returns rows as dicts."""
    from psycopg.rows import dict_row

    def run(query: str, params=None):
        with psycopg.connect(_TEST_DB, autocommit=True, row_factory=dict_row) as conn:
            cur = conn.execute(query, params)
            return cur.fetchall() if cur.description else []
    return run


@pytest.fixture(scope="session")
def new_match(sql):
    """Create a fresh, admin-driven match at ball zero, so a test is not affected by others."""
    from psycopg.types.json import Json
    from app.engine import new_game_state

    counter = iter(range(1, 10_000))

    def make(overs: int = 5) -> str:
        match_id = f"t{next(counter)}-{os.getpid()}"
        sql(
            """INSERT INTO matches (id, title, team_a, team_b, overs, auto_sim, sim_state)
               VALUES (%s, 'Test match', 'Jaipur Jaguars', 'Pune Panthers', %s, FALSE, %s)""",
            (match_id, overs, Json(new_game_state(1))),
        )
        return match_id
    return make


@pytest.fixture(scope="session")
def make_fan(client):
    """Sign up a throwaway fan and return their token."""
    counter = iter(range(1, 10_000))

    def make() -> str:
        n = next(counter)
        r = client.post("/api/auth/signup", json={
            "email": f"fan{n}-{os.getpid()}@example.com", "password": "longenough1", "name": f"Fan {n}"})
        assert r.status_code == 201, r.text
        return r.json()["token"]
    return make
