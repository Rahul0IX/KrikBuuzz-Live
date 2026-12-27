"""Settings, read once from the environment (and a repo-root .env file if present)."""
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")


def _required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Missing environment variable {name}. See .env.example.")
    return value


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc


@dataclass(frozen=True)
class Account:
    email: str
    password: str
    name: str


def _account(prefix: str, default_name: str) -> Account | None:
    email = os.environ.get(f"{prefix}_EMAIL")
    password = os.environ.get(f"{prefix}_PASSWORD")
    if not email or not password:
        return None
    return Account(email.strip().lower(), password, os.environ.get(f"{prefix}_NAME") or default_name)


@dataclass(frozen=True)
class Settings:
    database_url: str
    jwt_secret: str
    jwt_ttl_hours: int
    admin: Account | None
    fan: Account | None
    auto_sim: bool
    tick_ms: int
    signup_per_10min: int
    trusted_proxy_hops: int
    demo_overs: int
    keep_games: int
    llm_base_url: str
    llm_api_key: str | None
    llm_model: str
    llm_reasoning_effort: str | None
    commentary_per_min: int
    llm_only_when_watched: bool
    llm_timeout_s: int
    llm_concurrency: int
    redis_url: str | None
    catch_up_s: float
    client_dir: str | None
    vapid_public_key: str | None
    vapid_private_key: str | None
    vapid_subject: str


MAX_TICK_MS = 3000   # the demo match must show at least one ball every 3 seconds


def _tick_ms() -> int:
    """Time between simulated balls. Never slower than MAX_TICK_MS, whatever the environment says."""
    value = max(50, _int("SIM_TICK_MS", 2500))
    if value > MAX_TICK_MS:
        logging.getLogger("krikbuzz").warning(
            "SIM_TICK_MS=%s is slower than the 3 s the demo match must keep; using %s", value, MAX_TICK_MS)
        return MAX_TICK_MS
    return value


def load_settings() -> Settings:
    secret = _required("JWT_SECRET")
    if len(secret) < 32:
        raise RuntimeError("JWT_SECRET must be at least 32 characters")
    return Settings(
        database_url=_required("DATABASE_URL"),
        jwt_secret=secret,
        jwt_ttl_hours=_int("JWT_TTL_HOURS", 12),
        admin=_account("ADMIN", "Match Admin"),
        fan=_account("FAN", "Demo Fan"),
        auto_sim=os.environ.get("AUTO_SIM", "true").lower() != "false",
        tick_ms=_tick_ms(),
        signup_per_10min=_int("SIGNUP_PER_10MIN", 100),
        trusted_proxy_hops=max(0, _int("TRUSTED_PROXY_HOPS", 1)),
        demo_overs=_int("DEMO_OVERS", 20),
        keep_games=_int("KEEP_GAMES", 5),
        llm_base_url=(os.environ.get("LLM_BASE_URL") or "https://api.openai.com/v1").rstrip("/"),
        llm_api_key=os.environ.get("LLM_API_KEY") or None,
        llm_model=os.environ.get("LLM_MODEL") or "gpt-4o-mini",
        llm_reasoning_effort=os.environ.get("LLM_REASONING_EFFORT") or None,
        commentary_per_min=_int("COMMENTARY_PER_MIN", 0),
        llm_only_when_watched=(os.environ.get("LLM_ONLY_WHEN_WATCHED")
                               or os.environ.get("COMMENTARY_ONLY_WHEN_WATCHED") or "true").lower() != "false",
        llm_timeout_s=_int("LLM_TIMEOUT_S", 8),
        llm_concurrency=_int("LLM_CONCURRENCY", 4),
        redis_url=os.environ.get("REDIS_URL") or None,
        catch_up_s=float(os.environ.get("CATCH_UP_S") or 2),
        client_dir=os.environ.get("CLIENT_DIR") or None,
        vapid_public_key=os.environ.get("VAPID_PUBLIC_KEY") or None,
        vapid_private_key=os.environ.get("VAPID_PRIVATE_KEY") or None,
        vapid_subject=os.environ.get("VAPID_SUBJECT") or "mailto:admin@krikbuzz.test",
    )


settings = load_settings()
