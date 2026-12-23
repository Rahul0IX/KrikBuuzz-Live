"""Rule-based chat moderation. Returns the reason a message must be refused, or None if it is fine.

It looks through simple disguises (leetspeak, stretched letters, f.u.c.k, f u c k), but it is a
blocklist, so it will never catch everything. The blocklist is deliberately short and readable."""
import re
import unicodedata

BLOCKED_WORDS = {
    # English
    "fuck", "fucker", "fucking", "motherfucker", "shit", "bitch", "bastard", "asshole", "cunt",
    "dick", "dickhead", "slut", "whore", "wanker", "bullshit",
    # Hindi, in Latin script
    "madarchod", "behenchod", "bhenchod", "chutiya", "chutiye", "gandu", "bhosdike", "harami",
    "randi", "lauda", "kutta", "kamina",
    # abbreviations
    "kys", "stfu", "wtf",
}
BLOCKED_PHRASES = ("kill yourself", "go die", "hope you die")

_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})
_INVISIBLE = re.compile(r"[\u200b-\u200f\u2060\ufeff]")
_ACCENT = re.compile(r"(?<=[a-z])[\u0300-\u036f]+")
_TOKEN = re.compile(r"[a-z0-9@$]+")
_BANG_AS_I = re.compile(r"(?<=[a-z0-9])!(?=[a-z0-9])")  # sh!t, but not the "!" ending "shit!"
_LINK = re.compile(r"(https?://|www\.|\b[a-z0-9-]+\.(com|in|net|org|io|co|me|ly|xyz|tk|gg|link)\b)", re.I)
_RUN3 = re.compile(r"(.)\1{2,}")


def _tokens(text: str) -> list[str]:
    text = _INVISIBLE.sub("", unicodedata.normalize("NFKD", text).casefold())
    text = _BANG_AS_I.sub("i", _ACCENT.sub("", text))
    return _TOKEN.findall(text)


def _join_spelled_out(tokens: list[str]) -> list[str]:
    """'f u c k' and 'f.u.c.k' arrive as single-letter tokens: also try them joined."""
    out, run = [], []
    for token in tokens + [""]:
        if len(token) == 1:
            run.append(token)
            continue
        if len(run) >= 3:
            out.append("".join(run))
        run = []
    return out


def _variants(token: str) -> set[str]:
    word = token.translate(_LEET) if re.search(r"[a-z]", token) else token
    return {word, _RUN3.sub(r"\1", word), _RUN3.sub(r"\1\1", word)}


def check(text: str) -> str | None:
    """'profanity', 'link' or 'spam' when the text must be refused, else None."""
    if _LINK.search(text):
        return "link"
    tokens = _tokens(text)
    for token in tokens + _join_spelled_out(tokens):
        if _variants(token) & BLOCKED_WORDS:
            return "profanity"
    spaced = " " + " ".join(t.translate(_LEET) for t in tokens) + " "
    if any(f" {phrase} " in spaced for phrase in BLOCKED_PHRASES):
        return "profanity"
    letters = re.sub(r"\s", "", text)
    if len(letters) >= 12 and len(set(letters)) <= 2:
        return "spam"  # "aaaaaaaaaaaa", "!!!!!!!!!!!!!"
    if len(tokens) >= 6 and len(set(tokens)) == 1:
        return "spam"  # the same word over and over
    return None
