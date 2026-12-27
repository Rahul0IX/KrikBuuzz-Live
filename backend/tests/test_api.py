from concurrent.futures import ThreadPoolExecutor

import httpx

from .conftest import bearer


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


def test_signup_returns_token_and_fan_and_ignores_requested_role(client):
    r = client.post("/api/auth/signup", json={
        "email": "Asha@Example.com", "password": "longenough1", "name": "Asha", "role": "admin"})
    assert r.status_code == 201
    body = r.json()
    assert body["token"]
    assert body["user"]["email"] == "asha@example.com"
    assert body["user"]["role"] == "fan"
    assert "password_hash" not in body["user"]


def test_signup_validates_input_and_rejects_duplicates(client):
    assert client.post("/api/auth/signup", json={
        "email": "nope", "password": "longenough1", "name": "X"}).status_code == 400
    assert client.post("/api/auth/signup", json={
        "email": "a@b.co", "password": "short", "name": "X"}).status_code == 400
    assert client.post("/api/auth/signup", json={"email": "a@b.co"}).status_code == 400
    assert client.post("/api/auth/signup", json={
        "email": "asha@example.com", "password": "longenough1", "name": "Asha"}).status_code == 409


def test_login_works_and_wrong_credentials_give_a_generic_401(client):
    ok = client.post("/api/auth/login", json={"email": "asha@example.com", "password": "longenough1"})
    assert ok.status_code == 200 and ok.json()["token"]
    wrong = client.post("/api/auth/login", json={"email": "asha@example.com", "password": "wrongpass1"})
    unknown = client.post("/api/auth/login", json={"email": "ghost@example.com", "password": "wrongpass1"})
    assert wrong.status_code == 401 and unknown.status_code == 401
    assert wrong.json()["error"] == unknown.json()["error"]


def test_repeated_failed_logins_are_throttled(client):
    last = None
    for _ in range(10):
        last = client.post("/api/auth/login", json={"email": "victim@example.com", "password": "wrongpass1"})
    assert last.status_code == 429


def test_matches_list_includes_demo_and_practice(client):
    r = client.get("/api/matches")
    assert r.status_code == 200
    ids = [m["id"] for m in r.json()["matches"]]
    assert "demo" in ids and "practice" in ids


def test_simulate_is_admin_only(client, admin_token, fan_token):
    assert client.post("/api/matches/practice/simulate").status_code == 401
    assert client.post("/api/matches/practice/simulate", headers=bearer(fan_token)).status_code == 403
    assert client.post("/api/matches/practice/simulate", headers=bearer("not.a.token")).status_code == 401
    ok = client.post("/api/matches/practice/simulate", headers=bearer(admin_token), json={"balls": 3})
    assert ok.status_code == 200
    assert len(ok.json()["balls"]) == 3


def test_simulate_validates_ball_count_and_match_id(client, admin_token):
    h = bearer(admin_token)
    assert client.post("/api/matches/practice/simulate", headers=h, json={"balls": 1000}).status_code == 400
    assert client.post("/api/matches/practice/simulate", headers=h, json={"balls": "x"}).status_code == 400
    assert client.post("/api/matches/nope/simulate", headers=h).status_code == 404


def test_balls_have_gapless_increasing_seq_and_replay_with_since(client, admin_token):
    client.post("/api/matches/practice/simulate", headers=bearer(admin_token), json={"balls": 20})

    allr = client.get("/api/matches/practice/balls", params={"since": 0})
    assert allr.status_code == 200
    balls = allr.json()["balls"]
    seqs = [b["seq"] for b in balls]
    assert len(seqs) >= 23
    assert seqs == list(range(1, len(seqs) + 1))
    assert all(b["type"] == "ball" for b in balls)

    tail = client.get("/api/matches/practice/balls", params={"since": seqs[-5]}).json()["balls"]
    assert [b["seq"] for b in tail] == seqs[-4:]
    assert client.get("/api/matches/practice/balls", params={"since": seqs[-1]}).json()["balls"] == []

    assert client.get("/api/matches/practice/balls", params={"since": "abc"}).status_code == 400
    assert client.get("/api/matches/practice/balls", params={"since": "-1"}).status_code == 400
    assert client.get("/api/matches/nope/balls").status_code == 404


def test_concurrent_simulate_calls_never_duplicate_or_skip_a_seq(base_url, client, admin_token):
    before = client.get("/api/matches/practice/balls").json()["lastSeq"]

    def bowl(_):
        with httpx.Client(base_url=base_url, timeout=30) as c:
            return c.post("/api/matches/practice/simulate", headers=bearer(admin_token),
                          json={"balls": 5}).status_code

    with ThreadPoolExecutor(8) as pool:
        assert set(pool.map(bowl, range(8))) == {200}

    data = client.get("/api/matches/practice/balls", params={"since": 0}).json()
    assert data["lastSeq"] == before + 40
    assert [b["seq"] for b in data["balls"]] == list(range(1, len(data["balls"]) + 1))


def test_unknown_api_route_returns_json_404(client):
    r = client.get("/api/nothing-here")
    assert r.status_code == 404
    assert r.json()["error"]


def test_wrong_passwords_from_one_address_do_not_lock_the_owner_out(client):
    """Guessing at someone's email from one address must not stop them logging in from theirs."""
    attacker = {"X-Forwarded-For": "203.0.113.50"}
    owner = {"X-Forwarded-For": "198.51.100.77"}
    for _ in range(10):
        client.post("/api/auth/login", headers=attacker, json={"email": "fan@krikbuzz.test", "password": "wrong-pass1"})
    blocked = client.post("/api/auth/login", headers=attacker, json={"email": "fan@krikbuzz.test", "password": "Fan#12345"})
    assert blocked.status_code == 429                                        # the guesser is slowed down
    ok = client.post("/api/auth/login", headers=owner, json={"email": "fan@krikbuzz.test", "password": "Fan#12345"})
    assert ok.status_code == 200 and ok.json()["user"]["email"] == "fan@krikbuzz.test"
