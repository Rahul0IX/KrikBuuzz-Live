"""Ask the match without a language model.

When no model is configured, or it is down, over its quota or too slow, a question is matched against a
short list of patterns and answered from the same fixed tools (match_tools.py) with a fixed sentence
for each. No model is involved, so nothing can be invented: every number and name in an answer is
copied from what a tool returned (and the text is run through the same grounding check as a model
answer before it is returned). A question the patterns do not cover gets a plain statement of what
can be answered, never a guess."""
import json
import re

from . import grounding
from .match_tools import run_tool

HELP = ("I can't answer that right now. I can still answer questions about the score, run rate, "
        "top scorers, wickets, bowling figures, a particular over (for example \"over 5\") "
        "and the latest balls.")
NOT_YET = "No balls have been bowled yet."

_FUTURE = re.compile(r"\b(will|would|going to|gonna|predict|prediction|chances?|probab\w*|likely|should)\b")
_OVER = re.compile(r"\bover\s*(?:number\s*)?(\d{1,2})\b|\b(\d{1,2})(?:st|nd|rd|th)\s+over\b")
_FIRST = re.compile(r"\b(first|1st)\s+innings\b|\binnings\s*1\b")
_SECOND = re.compile(r"\b(second|2nd)\s+innings\b|\binnings\s*2\b|\bchas(?:e|ing)\b")


def _has(q: str, *words: str) -> bool:
    return any(re.search(rf"\b{w}", q) for w in words)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _innings_in(question: str) -> int | None:
    if _FIRST.search(question):
        return 1
    if _SECOND.search(question):
        return 2
    return None


def route(question: str) -> tuple[str, dict] | None:
    """Pick the tool and arguments for a question, or None if the patterns do not cover it."""
    q = " ".join(question.lower().replace("?", " ").split())
    innings = _innings_in(q)
    args = {"innings": innings} if innings else {}
    if _FUTURE.search(q):
        return None                              # the data holds the past, not forecasts
    if (m := _OVER.search(q)) and _has(q, "run rate", "economy", "rate"):
        return None                              # the data has an over's runs, not a rate for one over
    if m := _OVER.search(q):
        over = int(m.group(1) or m.group(2))
        return "get_over_summary", {"innings": innings or 0, "over": over}   # 0 means "current innings"
    if _has(q, "wicket", "dismiss", "fallen", "got out", "who is out", "who was out", "out so far"):
        return "get_wickets", args
    if _has(q, "bowler", "bowling", "economy", "bowled best", "most wickets", "took the most"):
        return "get_bowling_figures", {**args, "limit": 3}
    if _has(q, "run rate", "runrate", "required rate", "rrr", "scoring rate", "rpo", "run-rate"):
        return "get_run_rate", args
    if _has(q, "top scor", "highest scor", "most runs", "leading", "best bat", "top bat", "batter", "batsman",
            "batsmen", "strike rate", "fifty", "who scored", "who is scoring"):
        return "get_top_scorers", {**args, "limit": 3}
    if _has(q, "last ball", "latest", "recent", "last few", "last over", "just happened", "what happened"):
        return "get_recent_balls", {"limit": 6}
    if _has(q, "score", "total", "target", "need", "required", "winning", "won", "result", "chase", "lead",
            "how many runs", "overs"):
        return "get_scoreboard", {}
    return None


def _scoreboard_text(r: dict) -> str:
    parts = [f"{i['team']} {i['runs']}/{i['wickets']} after {i['overs']} overs (run rate {i['runRate']})"
             for i in r["innings"]]
    text = "; ".join(parts) + "."
    if r.get("result"):
        return f"{text} {r['result']}."
    if r.get("target") is not None and r.get("runsNeeded") is not None:
        text += f" Target {r['target']}: {_plural(r['runsNeeded'], 'run')} needed"
        if r.get("ballsRemaining") is not None:
            text += f" from {_plural(r['ballsRemaining'], 'ball')}"
        if r.get("requiredRate") is not None:
            text += f", required rate {r['requiredRate']}"
        text += "."
    return text


def _render(tool: str, r: dict) -> str:
    if "note" in r:
        return r["note"]
    if tool == "get_scoreboard":
        return _scoreboard_text(r)
    if tool == "get_run_rate":
        text = "; ".join(f"{x['team']} {x['runRate']} after {x['overs']} overs" for x in r["runRates"])
        if r.get("requiredRate") is not None:
            text += f"; required rate {r['requiredRate']}"
        return f"Run rate: {text}."
    if tool == "get_top_scorers":
        if not r["batters"]:
            return NOT_YET
        return "Top scorers: " + "; ".join(
            f"{b['name']} ({b['team']}) {b['runs']} off {b['ballsFaced']} balls, strike rate {b['strikeRate']}"
            for b in r["batters"]) + "."
    if tool == "get_wickets":
        if not r["totalWickets"]:
            return "No wickets have fallen yet."
        lines = []
        for w in r["wickets"]:
            how = w["how"] + (f", bowler {w['bowler']}" if w["bowler"] else "")
            lines.append(f"{w['batter']} ({how}) at {w['over']}")
        shown = f" (latest {len(lines)})" if r["totalWickets"] > len(lines) else ""
        return f"{_plural(r['totalWickets'], 'wicket')} so far{shown}: " + "; ".join(lines) + "."
    if tool == "get_bowling_figures":
        if not r["bowlers"]:
            return NOT_YET
        return "Bowling: " + "; ".join(
            f"{b['name']} {b['wickets']}/{b['runsConceded']} off {b['overs']} overs, economy {b['economy']}"
            for b in r["bowlers"]) + "."
    if tool == "get_over_summary":
        return (f"Over {r['overNumber']} of innings {r['innings']}: {_plural(r['runs'], 'run')}, "
                f"{_plural(r['wickets'], 'wicket')} from {r['deliveries']} {'delivery' if r['deliveries'] == 1 else 'deliveries'}.")
    if tool == "get_recent_balls":
        if not r["balls"]:
            return NOT_YET
        def line(b):
            what = f"WICKET ({b['wicket']})" if b["wicket"] else (b["extra"] or f"{b['runs']} run" + ("" if b["runs"] == 1 else "s"))
            return f"{b['over']} {b['bowler']} to {b['batter']}: {what}"
        return "Latest balls: " + "; ".join(line(b) for b in r["balls"]) + "."
    return HELP


async def current_innings(match_id: str) -> int:
    board = await run_tool(match_id, "get_scoreboard", {})
    return board["innings"][-1]["innings"] if "innings" in board else 1


async def answer(match_id: str, question: str) -> dict:
    """{"answer", "sources", "mode": "rules"}. Never raises for an unmatched question."""
    picked = route(question)
    if picked is None:
        return {"answer": HELP, "sources": [], "mode": "rules"}
    tool, args = picked
    if tool == "get_over_summary" and args["innings"] == 0:
        args = {**args, "innings": await current_innings(match_id)}
    try:
        result = await run_tool(match_id, tool, args)
    except ValueError:
        return {"answer": HELP, "sources": [], "mode": "rules"}
    text = _render(tool, result)
    # The sentences are fixed templates, so this should never fail; it is the same guard model text gets.
    if grounding.check(text, json.dumps(result, ensure_ascii=False) + " " + question) is not None \
            and "note" not in result:
        return {"answer": HELP, "sources": [], "mode": "rules"}
    return {"answer": text, "sources": [{"tool": tool, "args": args}], "mode": "rules"}
