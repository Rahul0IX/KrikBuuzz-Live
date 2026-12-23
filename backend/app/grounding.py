"""The check that keeps invented numbers and names out of model text.

The model is only ever shown facts it may use (a ball's data, or what the tools returned). Its text
is then compared with those facts in code. This is deliberately mechanical, so it does not depend on
the model behaving:
  - every number in the text must appear in the facts (digits, decimals, and the parts of "4.3")
  - every proper noun in the middle of a sentence must be a word that appears in the facts
It cannot judge whether a sentence is true, only that it brings nothing new. Words at the start of a
sentence are capitalised anyway, so they are not checked."""
import re

_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_WORD = re.compile(r"[A-Za-z][A-Za-z'-]*")

# Ordinary cricket vocabulary that may be capitalised mid-sentence without being a name.
CRICKET_WORDS = {"wicket", "four", "six", "wide", "no", "ball", "bye", "byes", "run", "runs", "out",
                 "over", "dot", "lbw", "bowled", "caught", "stumped", "leg"}


def numbers_in(text: str) -> set[str]:
    found = set()
    for token in _NUMBER.findall(text):
        found.add(token)
        if "." in token:
            whole, frac = token.split(".")
            found.update({whole, frac, token.rstrip("0").rstrip("."), str(float(token))})
    return found


def check(text: str, source: str) -> str | None:
    """None if `text` brings no number or name that `source` lacks, otherwise the reason."""
    extra = numbers_in(text) - numbers_in(source)
    if extra:
        return f"numbers not in the source: {sorted(extra)}"
    allowed = {w.lower() for w in _WORD.findall(source)} | CRICKET_WORDS
    for match in _WORD.finditer(text):
        word = match.group().rstrip(".")
        if len(word) < 2 or word.isupper() or not word[0].isupper():
            continue  # initials, emphasis in capitals, ordinary lowercase words
        before = text[:match.start()].rstrip()
        if not before or before[-1] in ".!?":
            continue  # sentence start
        if word.lower() not in allowed:
            return f"name not in the source: {word}"
    return None
