"""The check that keeps invented numbers and names out of model text.

The model is only ever shown facts it may use (a ball's data, or what the tools returned). Its text
is then compared with those facts in code. This is deliberately mechanical, so it does not depend on
the model behaving:
  - every number in the text must appear in the facts (digits, decimals, and the parts of "4.3")
  - every proper noun in the middle of a sentence must be a word that appears in the facts
  - numbers spelled out ("fifty") count as numbers, and milestone words ("century", "hat-trick") must
    appear in the facts themselves
  - with strict=True (used for answers to fans), the first word of a sentence is checked too, unless it
    is a plain opening word ("The", "Currently", ...)
It cannot judge whether a sentence is true, only that it brings nothing new. Callers must pass only
what the data said as the source: a number or name typed in a fan's question is not evidence."""
import re

_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_WORD = re.compile(r"[A-Za-z][A-Za-z'-]*")

# Ordinary cricket vocabulary that may be capitalised mid-sentence without being a name.
CRICKET_WORDS = {"wicket", "four", "six", "wide", "no", "ball", "bye", "byes", "run", "runs", "out",
                 "over", "dot", "lbw", "bowled", "caught", "stumped", "leg"}


# Numbers written as words. "one" is left out (it is also a pronoun), and "four" and "six" because
# they name boundaries as well as amounts; the digits in the facts cover those.
_NUMBER_WORDS = {"two": 2, "three": 3, "five": 5, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
                 "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
                 "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40,
                 "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100}
# Claims no tool or ball fact states in these words: they can only come from the writer.
_MILESTONES = {"century", "centuries", "ton", "fifties", "hat-trick", "hattrick", "duck", "double-century"}
# Plain words that may begin a sentence in an answer without being a name.
_OPENERS = {
    "the", "a", "an", "this", "that", "these", "those", "there", "here", "it", "its", "they", "their", "he",
    "his", "she", "her", "both", "each", "all", "no", "none", "yes", "so", "currently", "right", "now",
    "after", "at", "in", "on", "with", "for", "from", "by", "of", "as", "since", "so", "only", "just",
    "overall", "total", "top", "leading", "best", "most", "latest", "last", "first", "second", "third",
    "next", "current", "runs", "run", "wickets", "wicket", "overs", "over", "innings", "balls", "ball",
    "required", "target", "chasing", "batting", "bowling", "economy", "strike", "figures", "score",
    "scored", "bowled", "caught", "stumped", "lbw", "sorry", "unfortunately", "based", "according", "i",
    "we", "you", "if", "when", "while", "but", "and", "or", "also", "however", "still", "not", "nobody",
    "someone", "one", "two", "three", "four", "five", "six", "ten", "extras", "wides", "byes", "maidens",
}


def numbers_in(text: str) -> set[str]:
    found = set()
    for token in _NUMBER.findall(text):
        found.add(token)
        if "." in token:
            whole, frac = token.split(".")
            found.update({whole, frac, token.rstrip("0").rstrip("."), str(float(token))})
    return found


def check(text: str, source: str, strict: bool = False) -> str | None:
    """None if `text` brings no number or name that `source` lacks, otherwise the reason."""
    have = numbers_in(source)
    extra = numbers_in(text) - have
    if extra:
        return f"numbers not in the source: {sorted(extra)}"
    allowed = {w.lower() for w in _WORD.findall(source)} | CRICKET_WORDS
    lowered = text.lower()
    for word in re.findall(r"[a-z]+(?:-[a-z]+)?", lowered):
        if word in _NUMBER_WORDS and str(_NUMBER_WORDS[word]) not in have:
            return f"number not in the source: {word}"
        if word in _MILESTONES and word not in allowed:
            return f"claim not in the source: {word}"
    for match in _WORD.finditer(text):
        word = match.group().rstrip(".")
        if len(word) < 2 or word.isupper() or not word[0].isupper():
            continue  # initials, emphasis in capitals, ordinary lowercase words
        before = text[:match.start()].rstrip()
        starts_sentence = not before or before[-1] in ".!?"
        if starts_sentence and (not strict or word.lower() in _OPENERS):
            continue  # a sentence start is capitalised anyway
        if word.lower() not in allowed:
            return f"name not in the source: {word}"
    return None
