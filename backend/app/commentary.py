"""One line of commentary per ball, written in the background so it never delays the live feed.

The ball goes out on the WebSocket the moment it is stored. This module then asks the language
model for a line, stores it against the ball's seq and broadcasts it as a `commentary` message.

Grounding: the model is given only the facts of that one delivery (and the score after it) as JSON,
and told to use nothing else. Its answer is then checked in code: every number must appear in the
facts, and every proper noun mid-sentence must be a name from the facts. A line that fails the check,
a timeout, an error or an open circuit all fall back to a plain template built from the same facts,
so every ball gets a correct line even with the model down."""
import asyncio
import json
import logging
import re

from .db import fetch_one
from .llm import LLMError, llm
from .scoreboard import get_scoreboard
from .simulator import bus

log = logging.getLogger("krikbuzz.commentary")

MAX_PENDING = 100   # more than this waiting on the model and the template is used at once
MAX_LENGTH = 220

SYSTEM_PROMPT = (
    "You write one line of live cricket commentary for a single delivery. "
    "The user message is JSON with the only facts you may use. "
    "Write at most 25 words, plain text, one sentence or two short ones. "
    "Use only names and numbers that appear in the JSON. Do not add players, teams, records, "
    "statistics, weather, or anything else that is not in the JSON. Do not invent what the shot looked like "
    "beyond what the facts say. No quotation marks, no hashtags, no emoji."
)

_pending: set[asyncio.Task] = set()


def build_facts(ball: dict, board: dict | None) -> dict:
    """Everything the line may mention: this delivery and the score after it."""
    facts = {
        "over": ball["label"],
        "innings": ball["innings"],
        "bowler": ball["bowler"],
        "batter": ball["batter"],
        "runsScored": ball["runs"],
        "runsOffBat": ball["runsBat"],
        "extras": ball["extras"],
        "extraType": ball["extraType"],
        "legalDelivery": ball["legal"],
        "wicket": ball["wicket"],
        "wicketKind": ball["wicketKind"],
        "dismissed": ball["dismissed"],
        "inningsEnd": ball["inningsEnd"],
    }
    if board:
        line = next((i for i in board["innings"] if i["innings"] == ball["innings"]), None)
        if line:
            facts.update({"battingTeam": line["team"], "score": f"{line['runs']}/{line['wickets']}",
                          "oversBowled": line["overs"], "runRate": line["runRate"]})
        for key in ("target", "runsNeeded", "ballsRemaining", "result"):
            if board.get(key) is not None:
                facts[key] = board[key]
    return {k: v for k, v in facts.items() if v is not None and v is not False}


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def template_line(facts: dict) -> str:
    """A plain, always-correct line from the same facts the model gets."""
    score = f"{facts['battingTeam']} {facts['score']}" if "score" in facts else ""
    tail = f" {score}." if score else ""
    who = f"{facts['bowler']} to {facts['batter']}"
    runs = facts.get("runsScored", 0)
    if facts.get("wicket"):
        return f"WICKET! {facts['dismissed']} is out, {facts['wicketKind']}, bowled by {facts['bowler']}.{tail}"
    kind = facts.get("extraType")
    if kind == "wide":
        return f"Wide from {facts['bowler']}.{tail}"
    if kind == "noball":
        off_bat = facts.get("runsOffBat", 0)
        return f"No ball from {facts['bowler']}" + (f", and {_plural(off_bat, 'run')} off the bat." if off_bat else ".") + tail
    if kind == "bye":
        return f"{_plural(facts['extras'], 'bye')}. {who}.{tail}"
    if kind == "legbye":
        return f"{_plural(facts['extras'], 'leg bye')}. {who}.{tail}"
    if runs == 0:
        return f"Dot ball. {who}.{tail}"
    if runs == 4:
        return f"FOUR! {facts['batter']} finds the boundary off {facts['bowler']}.{tail}"
    if runs == 6:
        return f"SIX! {facts['batter']} sends {facts['bowler']} over the rope.{tail}"
    return f"{_plural(runs, 'run')}. {who}.{tail}"


# ---- the check that keeps invented numbers and names out ----

_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_WORD = re.compile(r"[A-Za-z][A-Za-z'-]*")
CRICKET_WORDS = {"wicket", "four", "six", "wide", "no", "ball", "bye", "byes", "run", "runs", "out",
                 "over", "dot", "lbw", "bowled", "caught", "stumped", "leg"}


def _numbers_in(text: str) -> set[str]:
    found = set()
    for token in _NUMBER.findall(text):
        found.add(token)
        if "." in token:
            whole, frac = token.split(".")
            found.update({whole, frac, token.rstrip("0").rstrip("."), str(float(token))})
    return found


def _facts_text(facts: dict) -> str:
    return json.dumps(facts, ensure_ascii=False)


def validate(text: str, facts: dict) -> tuple[str | None, str | None]:
    """(clean line, None) if the model's text is acceptable, else (None, reason)."""
    lines = [ln.strip() for ln in (text or "").strip().strip("\"'").splitlines() if ln.strip()]
    if len(lines) != 1:
        return None, "not a single line"
    line = re.sub(r"\s+", " ", lines[0])
    if len(line) > MAX_LENGTH:
        return None, "too long"

    allowed_numbers = _numbers_in(_facts_text(facts))
    extra = _numbers_in(line) - allowed_numbers
    if extra:
        return None, f"numbers not in the facts: {sorted(extra)}"

    allowed_words = {w.lower() for w in _WORD.findall(_facts_text(facts))} | CRICKET_WORDS
    for match in _WORD.finditer(line):
        word = match.group().rstrip(".")
        if len(word) < 2 or word.isupper() or not word[0].isupper():
            continue  # initials, emphasis in capitals, ordinary lowercase words
        before = line[:match.start()].rstrip()
        if not before or before[-1] in ".!?":
            continue  # sentence start: capitalised anyway
        if word.lower() not in allowed_words:
            return None, f"name not in the facts: {word}"
    return line, None


async def write_line(ball: dict, board: dict | None, use_llm: bool = True) -> tuple[str, str]:
    """(line, source) where source is 'llm' or 'template'."""
    facts = build_facts(ball, board)
    if use_llm and llm.available:
        try:
            message = await llm.complete(
                [{"role": "system", "content": SYSTEM_PROMPT},
                 {"role": "user", "content": json.dumps(facts, ensure_ascii=False)}],
                max_tokens=80, temperature=0.7)
            line, reason = validate(message.get("content") or "", facts)
            if line:
                return line, "llm"
            log.info("commentary for seq %s rejected: %s", ball["seq"], reason)
        except LLMError as exc:
            log.warning("commentary for seq %s fell back to a template: %s", ball["seq"], exc)
    return template_line(facts), "template"


async def _process(ball: dict, use_llm: bool) -> None:
    try:
        board = await get_scoreboard(ball["matchId"], upto_seq=ball["seq"])
        text, source = await write_line(ball, board, use_llm)
        stored = await fetch_one(
            """UPDATE balls SET commentary = %s, commentary_source = %s
                WHERE match_id = %s AND seq = %s AND commentary IS NULL RETURNING seq""",
            (text, source, ball["matchId"], ball["seq"]),
        )
        if stored:  # the ball may have been pruned meanwhile
            await bus.publish({"type": "commentary", "matchId": ball["matchId"], "seq": ball["seq"],
                               "text": text, "source": source}, topic="commentary")
    except Exception:
        log.exception("commentary for seq %s failed", ball.get("seq"))


async def on_ball(ball: dict) -> None:
    """Bus subscriber. Returns at once; the line is produced in the background."""
    use_llm = len(_pending) < MAX_PENDING   # behind by too much: skip the model, keep the feed honest
    task = asyncio.create_task(_process(ball, use_llm))
    _pending.add(task)
    task.add_done_callback(_pending.discard)


async def shutdown() -> None:
    for task in list(_pending):
        task.cancel()
    await asyncio.gather(*_pending, return_exceptions=True)
