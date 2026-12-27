"""Signup, login, bearer tokens and server-enforced roles."""
import asyncio
import re
import time
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request
from psycopg.errors import UniqueViolation
from pydantic import BaseModel

from .config import settings
from .db import fetch_one
from .clientip import client_ip
from .ratelimit import SlidingWindowLimiter

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")
MAX_PASSWORD_BYTES = 72  # bcrypt ignores everything past this

# Hash to compare against when the email is unknown, so timing does not reveal who is registered.
_DUMMY_HASH = bcrypt.hashpw(b"not-a-real-password", bcrypt.gensalt(10)).decode()


def public_user(u: dict) -> dict:
    return {"id": u["id"], "email": u["email"], "name": u["name"], "role": u["role"]}


async def _hash(password: str) -> str:
    raw = password.encode()[:MAX_PASSWORD_BYTES]
    return (await asyncio.to_thread(bcrypt.hashpw, raw, bcrypt.gensalt(10))).decode()


async def _verify(password: str, hashed: str) -> bool:
    raw = password.encode()[:MAX_PASSWORD_BYTES]
    return await asyncio.to_thread(bcrypt.checkpw, raw, hashed.encode())


def sign_token(user: dict) -> str:
    exp = datetime.now(timezone.utc) + timedelta(hours=settings.jwt_ttl_hours)
    return jwt.encode({"sub": str(user["id"]), "role": user["role"], "exp": exp},
                      settings.jwt_secret, algorithm="HS256")


def verify_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None


# Tiny cache so every request does not hit the database for the same user.
# The role always comes from the database row, never from the token alone.
_USER_TTL_S = 10.0
_user_cache: dict[int, tuple[float, dict | None]] = {}


def clear_user_cache() -> None:
    _user_cache.clear()


async def _load_user(user_id: int) -> dict | None:
    hit = _user_cache.get(user_id)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    user = await fetch_one("SELECT id, email, name, role FROM users WHERE id = %s", (user_id,))
    if len(_user_cache) > 5000:
        _user_cache.clear()
    _user_cache[user_id] = (time.monotonic() + _USER_TTL_S, user)
    return user


async def user_from_token(token: str | None) -> dict | None:
    claims = verify_token(token) if token else None
    if not claims:
        return None
    try:
        return await _load_user(int(claims["sub"]))
    except (KeyError, ValueError):
        return None


async def optional_user(request: Request) -> dict | None:
    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else None
    return await user_from_token(token)


async def current_user(user: dict | None = Depends(optional_user)) -> dict:
    if user is None:
        raise HTTPException(401, "Authentication required")
    return user


def require_role(role: str):
    async def dependency(user: dict = Depends(current_user)) -> dict:
        if user["role"] != role:
            raise HTTPException(403, f"Requires {role} role")
        return user
    return dependency


# Failed-login throttle, kept per client address so that nobody can lock a real owner out of their own
# account by guessing wrong passwords from somewhere else: 8 failures per (address, email) and 40 per
# address, each per 5 minutes.
_MAX_FAILS = 8
_MAX_FAILS_PER_ADDRESS = 40
_FAIL_WINDOW_S = 300.0
_failures: dict[tuple, tuple[int, float]] = {}


def _count(key: tuple) -> int:
    rec = _failures.get(key)
    if rec is None:
        return 0
    if rec[1] < time.monotonic():
        _failures.pop(key, None)
        return 0
    return rec[0]


def _throttled(ip: str, email: str) -> bool:
    return _count((ip, email)) >= _MAX_FAILS or _count((ip,)) >= _MAX_FAILS_PER_ADDRESS


def _record_failure(ip: str, email: str) -> None:
    now = time.monotonic()
    for key in ((ip, email), (ip,)):
        rec = _failures.get(key)
        if rec is None or rec[1] < now:
            _failures[key] = (1, now + _FAIL_WINDOW_S)
        else:
            _failures[key] = (rec[0] + 1, rec[1])
    if len(_failures) > 10_000:
        _failures.clear()


async def create_user(email: str, password: str, name: str, role: str = "fan") -> dict:
    return await fetch_one(
        """INSERT INTO users (email, name, password_hash, role) VALUES (%s, %s, %s, %s)
           RETURNING id, email, name, role""",
        (email, name, await _hash(password), role),
    )


async def seed_users() -> None:
    """Make sure the configured admin and demo fan exist, with the configured role."""
    for account, role in ((settings.admin, "admin"), (settings.fan, "fan")):
        if account is None:
            continue
        await fetch_one(
            """INSERT INTO users (email, name, password_hash, role) VALUES (%s, %s, %s, %s)
               ON CONFLICT (email) DO UPDATE
                 SET role = EXCLUDED.role, password_hash = EXCLUDED.password_hash, name = EXCLUDED.name
               RETURNING id""",
            (account.email, account.name, await _hash(account.password), role),
        )
    clear_user_cache()


class SignupIn(BaseModel):
    email: str
    password: str
    name: str


class LoginIn(BaseModel):
    email: str
    password: str


router = APIRouter(prefix="/api/auth", tags=["auth"])


# Sign-ups per client address. Generous on purpose (a class or a test run shares one address),
# but a script that makes thousands of accounts is stopped. Kept per process, like the other limiters.
signup_limiter = SlidingWindowLimiter(settings.signup_per_10min, 600.0)


@router.post("/signup", status_code=201)
async def signup(body: SignupIn, request: Request):
    wait = signup_limiter.hit(client_ip(request))
    if wait:
        raise HTTPException(429, "Too many sign-ups from this address. Try again later.",
                            headers={"Retry-After": str(int(wait) + 1)})
    email = body.email.strip().lower()
    name = body.name.strip()
    if not EMAIL_RE.match(email) or len(email) > 254:
        raise HTTPException(400, "A valid email is required")
    if not 8 <= len(body.password) <= 128 or len(body.password.encode()) > MAX_PASSWORD_BYTES:
        raise HTTPException(400, "Password must be 8 to 72 characters")
    if not 1 <= len(name) <= 60:
        raise HTTPException(400, "Name must be 1 to 60 characters")

    # Role is never taken from the request: everyone who signs up is a fan.
    try:
        user = await create_user(email, body.password, name, "fan")
    except UniqueViolation:
        raise HTTPException(409, "That email is already registered") from None
    return {"token": sign_token(user), "user": public_user(user)}


@router.post("/login")
async def login(body: LoginIn, request: Request):
    email = body.email.strip().lower()
    if not email or not body.password:
        raise HTTPException(400, "Email and password are required")
    ip = client_ip(request)
    if _throttled(ip, email):
        raise HTTPException(429, "Too many failed attempts. Try again in a few minutes.")

    row = await fetch_one("SELECT * FROM users WHERE email = %s", (email,))
    ok = await _verify(body.password, row["password_hash"] if row else _DUMMY_HASH)
    if row is None or not ok:
        _record_failure(ip, email)
        raise HTTPException(401, "Invalid email or password")
    _failures.pop((ip, email), None)
    return {"token": sign_token(row), "user": public_user(row)}


@router.get("/me")
async def me(user: dict = Depends(current_user)):
    return {"user": public_user(user)}
