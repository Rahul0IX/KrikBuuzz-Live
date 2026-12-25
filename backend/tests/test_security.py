"""Browser-facing safety headers, and the per-address sign-up limit."""
import uuid

import httpx


def test_responses_carry_safety_headers(client):
    r = client.get("/api/health")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["referrer-policy"] == "no-referrer"
    csp = r.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp and "script-src 'self'" in csp
    assert "strict-transport-security" not in r.headers      # plain http: no HSTS


def test_errors_carry_them_too(client):
    r = client.get("/api/nope")
    assert r.status_code == 404 and r.headers["x-content-type-options"] == "nosniff"


def test_api_docs_are_left_out_of_the_content_policy(client):
    r = client.get("/docs")
    assert r.status_code == 200
    assert "content-security-policy" not in r.headers
    assert r.headers["x-frame-options"] == "DENY"


def test_hsts_is_sent_only_over_https():
    import asyncio
    from app.security import SecurityHeaders

    async def inner(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": [(b"x-frame-options", b"SAMEORIGIN")]})

    async def headers_for(scheme):
        seen = {}

        async def send(message):
            if message["type"] == "http.response.start":
                seen.update({k.decode(): v.decode() for k, v in message["headers"]})
        await SecurityHeaders(inner)({"type": "http", "scheme": scheme, "path": "/"}, None, send)
        return seen

    https, http = asyncio.run(headers_for("https")), asyncio.run(headers_for("http"))
    assert "strict-transport-security" in https and "strict-transport-security" not in http
    assert https["x-frame-options"] == "SAMEORIGIN"        # a header the app set itself is kept


def test_signups_are_limited_per_address(second_instance):
    url = second_instance(redis=False, extra_env={"SIGNUP_PER_10MIN": "3"})
    with httpx.Client(base_url=url, timeout=10) as c:
        codes = []
        for _ in range(5):
            r = c.post("/api/auth/signup", json={
                "email": f"flood-{uuid.uuid4().hex[:10]}@example.com", "password": "password123", "name": "Flood"})
            codes.append(r.status_code)
        assert codes == [201, 201, 201, 429, 429]
        assert int(r.headers["retry-after"]) >= 1
        # Logging in is not affected by the sign-up limit.
        assert c.post("/api/auth/login", json={"email": "nobody@example.com", "password": "x"}).status_code in (400, 401)
