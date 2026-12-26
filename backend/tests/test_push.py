"""Wicket notifications: subscribing, who is notified and when, dead subscriptions, and the real request."""
import base64
import http.server
import importlib.util
import json
import os
import threading
import time
import uuid
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from app import push

from .conftest import bearer

_spec = importlib.util.spec_from_file_location("gen_vapid", Path(__file__).resolve().parents[1] / "scripts" / "gen_vapid.py")
gen_vapid = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen_vapid)

b64 = lambda raw: base64.urlsafe_b64encode(raw).rstrip(b"=").decode()  # noqa: E731


def browser_keys() -> dict:
    """What a browser hands over when it subscribes: a P-256 public key and a 16-byte secret."""
    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return {"p256dh": b64(public), "auth": b64(os.urandom(16))}


def endpoint(host="fcm.googleapis.com"):
    return f"https://{host}/fcm/send/{uuid.uuid4().hex}"


@pytest.fixture
def push_on(monkeypatch):
    monkeypatch.setattr(push, "enabled", True)
    sent = []

    def fake_send(sub, payload):
        sent.append((sub["endpoint"], json.loads(payload)))
    monkeypatch.setattr(push, "_send_sync", fake_send)
    return sent


def subscribe(client, token, match, ep=None, keys=None):
    return client.post("/api/push/subscribe", headers=bearer(token), json={
        "matchId": match, "endpoint": ep or endpoint(), "keys": keys or browser_keys()})


def play_until_wicket(client, admin_token, match, limit=300):
    for _ in range(limit):
        balls = client.post(f"/api/matches/{match}/simulate", headers=bearer(admin_token), json={"balls": 1}).json()["balls"]
        if balls[0]["wicket"]:
            return balls[0]
    raise AssertionError("no wicket in the simulated balls")


def wait_for(cond, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


def test_the_key_endpoint_says_whether_notifications_exist(client, push_on, monkeypatch):
    r = client.get("/api/push/key")
    assert r.status_code == 200 and r.json()["enabled"] is True
    monkeypatch.setattr(push, "enabled", False)
    assert client.get("/api/push/key").json() == {"enabled": False, "publicKey": None}


def test_subscribing_needs_login_a_known_match_and_a_real_push_service(client, make_fan, new_match, push_on):
    m, fan = new_match(), make_fan()
    body = {"matchId": m, "endpoint": endpoint(), "keys": browser_keys()}
    assert client.post("/api/push/subscribe", json=body).status_code == 401
    assert subscribe(client, fan, m).status_code == 201
    assert subscribe(client, fan, "no-such-match").status_code == 404
    for bad in ("http://fcm.googleapis.com/x", "https://example.com/push", "https://127.0.0.1/x",
                "https://fcm.googleapis.com.evil.test/x", "https://user@fcm.googleapis.com/x",
                "https://fcm.googleapis.com:8443/x", "file:///etc/passwd"):
        assert subscribe(client, fan, m, ep=bad).status_code == 400, bad
    for host in ("updates.push.services.mozilla.com", "web.push.apple.com", "wns2-par02p.notify.windows.com"):
        assert subscribe(client, fan, m, ep=endpoint(host)).status_code in (201, 409), host


def test_subscribing_is_refused_when_the_server_has_no_keys(client, make_fan, new_match, monkeypatch):
    monkeypatch.setattr(push, "enabled", False)
    assert subscribe(client, make_fan(), new_match()).status_code == 503


def test_the_same_browser_subscribing_twice_is_one_subscription_and_there_is_a_cap(client, make_fan, new_match, push_on, sql):
    m, fan = new_match(), make_fan()
    ep = endpoint()
    assert subscribe(client, fan, m, ep=ep).status_code == 201
    assert subscribe(client, fan, m, ep=ep).status_code == 201
    assert len(sql("SELECT 1 FROM push_subscriptions WHERE endpoint = %s", (ep,))) == 1
    codes = [subscribe(client, fan, m).status_code for _ in range(push.MAX_PER_USER + 1)]
    assert codes[-1] == 409 and codes.count(201) == push.MAX_PER_USER - 1


def test_unsubscribing_removes_only_your_own(client, make_fan, new_match, push_on, sql):
    m, fan, other = new_match(), make_fan(), make_fan()
    ep = endpoint()
    subscribe(client, fan, m, ep=ep)
    client.post("/api/push/unsubscribe", headers=bearer(other), json={"endpoint": ep})
    assert len(sql("SELECT 1 FROM push_subscriptions WHERE endpoint = %s", (ep,))) == 1
    assert client.post("/api/push/unsubscribe", headers=bearer(fan), json={"endpoint": ep}).status_code == 204
    assert sql("SELECT 1 FROM push_subscriptions WHERE endpoint = %s", (ep,)) == []


def test_a_wicket_notifies_only_that_matchs_subscribers_with_a_grounded_line(
        client, make_fan, new_match, admin_token, push_on):
    m, other_match = new_match(), new_match()
    ep, other_ep = endpoint(), endpoint()
    subscribe(client, make_fan(), m, ep=ep)
    subscribe(client, make_fan(), other_match, ep=other_ep)
    ball = play_until_wicket(client, admin_token, m)
    assert wait_for(lambda: any(e == ep for e, _ in push_on))
    time.sleep(0.3)
    assert [e for e, _ in push_on] == [ep]                       # nobody from the other match, and only once
    payload = push_on[0][1]
    assert payload["title"] == "Wicket!" and payload["matchId"] == m and payload["seq"] == ball["seq"]
    assert payload["body"].startswith("WICKET!") and ball["dismissed"] in payload["body"]


def test_one_notification_per_wicket_and_none_for_other_balls(client, make_fan, new_match, admin_token, push_on):
    m = new_match()
    subscribe(client, make_fan(), m)
    wickets = 0
    for _ in range(60):
        ball = client.post(f"/api/matches/{m}/simulate", headers=bearer(admin_token), json={"balls": 1}).json()["balls"][0]
        wickets += bool(ball["wicket"])
    assert wickets >= 1 and wait_for(lambda: len(push_on) == wickets)
    time.sleep(0.4)
    assert len(push_on) == wickets and len({p["seq"] for _, p in push_on}) == wickets


def test_a_subscription_the_push_service_has_dropped_is_deleted(client, make_fan, new_match, admin_token, push_on, monkeypatch, sql):
    class Gone(Exception):
        response = type("R", (), {"status_code": 410})()

    def gone(sub, payload):
        raise Gone("gone")
    monkeypatch.setattr(push, "_send_sync", gone)
    m, ep = new_match(), endpoint()
    subscribe(client, make_fan(), m, ep=ep)
    play_until_wicket(client, admin_token, m)
    assert wait_for(lambda: sql("SELECT 1 FROM push_subscriptions WHERE endpoint = %s", (ep,)) == [])


def test_one_failing_subscription_does_not_stop_the_others(client, make_fan, new_match, admin_token, push_on, monkeypatch):
    good, bad = endpoint(), endpoint()
    delivered = []

    def flaky(sub, payload):
        if sub["endpoint"] == bad:
            raise RuntimeError("push service down")
        delivered.append(sub["endpoint"])
    monkeypatch.setattr(push, "_send_sync", flaky)
    m = new_match()
    subscribe(client, make_fan(), m, ep=bad)
    subscribe(client, make_fan(), m, ep=good)
    play_until_wicket(client, admin_token, m)
    assert wait_for(lambda: good in delivered)


def test_the_real_request_is_encrypted_and_signed(monkeypatch):
    """Send with the real library to a local server and look at what arrives (no push service involved)."""
    received = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            received["headers"] = {k.lower(): v for k, v in self.headers.items()}
            received["body"] = self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(201)
            self.end_headers()

        def log_message(self, *a):
            pass
    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    public, private = gen_vapid.generate()
    monkeypatch.setattr(push, "settings", type("S", (), {"vapid_private_key": private, "vapid_public_key": public,
                                                         "vapid_subject": "mailto:ops@example.com"})())
    keys = browser_keys()
    try:
        push._send_sync({"endpoint": f"http://127.0.0.1:{server.server_port}/push", **keys}, json.dumps({"body": "WICKET!"}))
    finally:
        server.shutdown()
    h = received["headers"]
    assert h["content-encoding"] == "aes128gcm" and h["urgency"] == "high" and h["ttl"] == str(push.TTL_S)
    assert h["authorization"].startswith("vapid t=") and f"k={public}" in h["authorization"]
    assert b"WICKET" not in received["body"] and len(received["body"]) > 60        # encrypted, not plain text
