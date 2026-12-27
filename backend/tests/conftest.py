"""API tests run the real app (uvicorn in a thread) against a real, empty Postgres database.

Set TEST_DATABASE_URL (see .env.example). The database is wiped at the start of the run."""
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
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


def _early_free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


FAKE_LLM_PORT = _early_free_port()
REDIS_BIN = shutil.which("redis-server")
REDIS_PORT = _early_free_port()
os.environ.update({
    "DATABASE_URL": _TEST_DB or "postgresql://unused:unused@127.0.0.1:1/unused",
    "JWT_SECRET": "test-secret-test-secret-test-secret-123456",
    "AUTO_SIM": "false",
    "ADMIN_EMAIL": "admin@krikbuzz.test",
    "ADMIN_PASSWORD": "Admin#12345",
    "FAN_EMAIL": "fan@krikbuzz.test",
    "FAN_PASSWORD": "Fan#12345",
    # The app talks to a local stand-in for the model API (see FakeLLM below), never a real one.
    "LLM_BASE_URL": f"http://127.0.0.1:{FAKE_LLM_PORT}/v1",
    "LLM_API_KEY": "test-key",
    "LLM_TIMEOUT_S": "1",
    "LLM_ONLY_WHEN_WATCHED": "false",   # most tests bowl over REST with no fan connected
    "CATCH_UP_S": "1",
    # The suite signs up well over a hundred throwaway fans from one address; the limit itself is
    # tested separately (test_security.py), on its own server process with a tiny limit.
    "SIGNUP_PER_10MIN": "100000",
})
if REDIS_BIN:   # the relay tests need a real Redis; without one they are skipped and the app runs without it
    os.environ["REDIS_URL"] = f"redis://127.0.0.1:{REDIS_PORT}/0"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeLLM:
    """A stand-in for an OpenAI-compatible chat completions API.

    `responder(payload) -> message dict` decides each answer; the default writes a correct
    commentary line from the facts it is given. Tests replace it to simulate bad or failing models."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.reset()

    def reset(self) -> None:
        self.calls.clear()
        self.responder = self.commentary_from_facts
        self.status = 200
        self.delay = 0.0

    @staticmethod
    def commentary_from_facts(payload: dict) -> dict:
        system = payload["messages"][0]["content"]
        if "moderate" in system:   # a chat moderation request
            return {"role": "assistant", "content": '{"verdict":"allow"}'}
        if "summarise one innings" in system:
            facts = json.loads(payload["messages"][-1]["content"])
            top = facts["topBatters"][0]
            lines = [f"{top['name']} made {top['runs']} for {facts['team']}.",
                     f"{facts['team']} finished on {facts['runs']}/{facts['wickets']}.",
                     f"The innings lasted {facts['overs']} overs."]
            return {"role": "assistant", "content": json.dumps({"highlights": lines})}
        facts = json.loads(payload["messages"][-1]["content"])
        runs = facts["runsScored"]
        line = f"{facts['bowler']} to {facts['batter']}, {runs} run{'s' if runs != 1 else ''}."
        if "battingTeam" in facts:
            line += f" {facts['battingTeam']} {facts['score']}."
        return {"role": "assistant", "content": line}

    def app(self):
        from starlette.applications import Starlette
        from starlette.responses import JSONResponse
        from starlette.routing import Route

        async def completions(request):
            payload = await request.json()
            self.calls.append(payload)
            if self.delay:
                await asyncio.sleep(self.delay)
            if self.status != 200:
                return JSONResponse({"error": "simulated failure"}, status_code=self.status)
            return JSONResponse({"choices": [{"message": self.responder(payload)}]})

        return Starlette(routes=[Route("/v1/chat/completions", completions, methods=["POST"])])


_fake_llm = FakeLLM()


@pytest.fixture(scope="session")
def _fake_llm_server():
    import uvicorn
    server = uvicorn.Server(uvicorn.Config(_fake_llm.app(), host="127.0.0.1", port=FAKE_LLM_PORT, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 15
    while not server.started:
        if time.time() > deadline:
            raise RuntimeError("fake LLM did not start")
        time.sleep(0.05)
    yield
    server.should_exit = True
    thread.join(timeout=10)


@pytest.fixture
def fake_llm(_fake_llm_server, base_url):
    """The fake model API, reset for this test. The app's breaker is reset too."""
    from app.llm import llm
    _fake_llm.reset()
    llm.reset()
    yield _fake_llm
    _fake_llm.reset()
    llm.reset()


@pytest.fixture(scope="session")
def _redis_server():
    if not REDIS_BIN:
        yield None
        return
    proc = subprocess.Popen([REDIS_BIN, "--port", str(REDIS_PORT), "--bind", "127.0.0.1", "--save", "",
                             "--appendonly", "no"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", REDIS_PORT), timeout=0.2):
                break
        except OSError:
            time.sleep(0.05)
    else:
        proc.kill()
        raise RuntimeError("redis-server did not start")
    yield REDIS_PORT
    proc.terminate()
    proc.wait(timeout=10)


@pytest.fixture(scope="session")
def second_instance(base_url, _redis_server):
    """Start another server process on the same database: `start(redis=True)` returns its base URL.
    The in-process app is instance A; this is instance B."""
    started = []

    def start(redis: bool = True, extra_env: dict | None = None) -> str:
        port = _free_port()
        env = dict(os.environ, AUTO_SIM="false", CATCH_UP_S="0.5", LLM_API_KEY="",
                   REDIS_URL=os.environ.get("REDIS_URL", "") if redis else "", **(extra_env or {}))
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port),
             "--log-level", "warning"],
            cwd=str(Path(__file__).resolve().parents[1]), env=env)
        started.append(proc)
        url = f"http://127.0.0.1:{port}"
        deadline = time.time() + 20
        while time.time() < deadline:
            try:
                if httpx.get(f"{url}/api/health", timeout=0.5).status_code == 200:
                    time.sleep(0.5 if redis else 0.1)   # let the Redis subscription settle
                    return url
            except httpx.HTTPError:
                time.sleep(0.1)
        raise RuntimeError("second instance did not start")

    yield start
    for proc in started:
        proc.terminate()
    for proc in started:
        proc.wait(timeout=10)


@pytest.fixture(scope="session")
def base_url(_fake_llm_server, _redis_server):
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
