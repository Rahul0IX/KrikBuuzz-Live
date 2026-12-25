"""Admin chat moderation: delete a message for everyone, mute a fan for a while."""
import asyncio

from websockets.asyncio.client import connect

from .conftest import bearer
from .test_chat import say
from .test_ws import recv_json, snapshot, ws_url


def user_id(client, token) -> int:
    return client.get("/api/auth/me", headers=bearer(token)).json()["user"]["id"]


def post(client, token, match, text):
    r = say(client, token, match, text)
    assert r.status_code == 201, r.text
    return r.json()["message"]


def test_only_an_admin_can_delete_or_mute(client, make_fan, new_match):
    m, fan, other = new_match(), make_fan(), make_fan()
    msg = post(client, fan, m, "hello")
    uid = user_id(client, other)
    assert client.delete(f"/api/matches/{m}/chat/{msg['id']}").status_code == 401
    assert client.delete(f"/api/matches/{m}/chat/{msg['id']}", headers=bearer(fan)).status_code == 403
    assert client.post(f"/api/matches/{m}/chat/mute", headers=bearer(fan), json={"userId": uid}).status_code == 403
    assert client.delete(f"/api/matches/{m}/chat/mute/{uid}", headers=bearer(fan)).status_code == 403
    assert any(x["id"] == msg["id"] for x in client.get(f"/api/matches/{m}/chat").json()["messages"])


def test_delete_is_broadcast_and_gone_from_history(client, base_url, make_fan, new_match, admin_token):
    m, fan = new_match(), make_fan()
    keep, bad = post(client, fan, m, "good over"), post(client, fan, m, "bad message")

    async def run():
        async with connect(ws_url(base_url, matchId=m, since=0)) as ws:
            await snapshot(ws)
            r = await asyncio.to_thread(client.delete, f"/api/matches/{m}/chat/{bad['id']}", headers=bearer(admin_token))
            assert r.status_code == 200 and r.json() == {"removed": bad["id"]}
            while True:
                msg = await recv_json(ws)
                if msg["type"] == "chat_removed":
                    return msg
    removed = asyncio.run(asyncio.wait_for(run(), 10))
    assert removed == {"type": "chat_removed", "matchId": m, "id": bad["id"]}
    ids = [x["id"] for x in client.get(f"/api/matches/{m}/chat").json()["messages"]]
    assert ids == [keep["id"]]
    # A newcomer's history does not have it either, and a second delete is a 404.
    assert client.delete(f"/api/matches/{m}/chat/{bad['id']}", headers=bearer(admin_token)).status_code == 404


def test_a_message_can_only_be_deleted_from_its_own_match(client, make_fan, new_match, admin_token):
    m, other, fan = new_match(), new_match(), make_fan()
    msg = post(client, fan, m, "hello")
    assert client.delete(f"/api/matches/{other}/chat/{msg['id']}", headers=bearer(admin_token)).status_code == 404
    assert any(x["id"] == msg["id"] for x in client.get(f"/api/matches/{m}/chat").json()["messages"])


def test_a_muted_fan_cannot_post_until_unmuted_and_can_still_read(client, make_fan, new_match, admin_token):
    m, fan = new_match(), make_fan()
    uid = user_id(client, fan)
    post(client, fan, m, "before")
    r = client.post(f"/api/matches/{m}/chat/mute", headers=bearer(admin_token), json={"userId": uid, "minutes": 5})
    assert r.status_code == 200 and r.json()["userId"] == uid and r.json()["mutedUntil"]
    refused = say(client, fan, m, "after")
    assert refused.status_code == 403 and "muted" in refused.json()["error"]
    assert client.get(f"/api/matches/{m}/chat").status_code == 200            # reading is open
    assert client.delete(f"/api/matches/{m}/chat/mute/{uid}", headers=bearer(admin_token)).status_code == 200
    assert say(client, fan, m, "back again").status_code == 201


def test_a_mute_ends_by_itself(client, make_fan, new_match, admin_token, sql):
    m, fan = new_match(), make_fan()
    uid = user_id(client, fan)
    client.post(f"/api/matches/{m}/chat/mute", headers=bearer(admin_token), json={"userId": uid, "minutes": 5})
    sql("UPDATE users SET chat_muted_until = now() - interval '1 second' WHERE id = %s", (uid,))
    assert say(client, fan, m, "time served").status_code == 201


def test_mute_input_is_checked(client, make_fan, new_match, admin_token):
    m, fan = new_match(), make_fan()
    uid = user_id(client, fan)
    admin_id = user_id(client, admin_token)
    h = bearer(admin_token)
    for minutes in (0, -5, 24 * 60 + 1):
        assert client.post(f"/api/matches/{m}/chat/mute", headers=h, json={"userId": uid, "minutes": minutes}).status_code == 400
    assert client.post(f"/api/matches/{m}/chat/mute", headers=h, json={"userId": 99_999_999}).status_code == 404
    assert client.post(f"/api/matches/{m}/chat/mute", headers=h, json={"userId": admin_id}).status_code == 400
