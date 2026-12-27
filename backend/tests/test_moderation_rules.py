"""The blocklist is the only moderation when the model is unavailable, so it has to hold up on its own."""
import pytest

from app.moderation import check

ABUSIVE = [
    "you are a f.u.c.k.i.n.g idiot", "f.u.c.k", "fuckin umpire", "fvck this", "fck you", "FUCKKKK", "fuuuuck",
    "a$$hole", "shitty umpire", "madarchod", "you idiot", "what a moron", "stupid idiot umpire",
    "n1gger", "retard", "rape", "go back to your country",
    "I will find you and kill you", "I'll kill him", "kill yourself", "you will die", "hope he dies",
    "bsdk bowler", "BSDK umpire", "lauda", "gaandu", "you chink", "scam.xyz win money", "pay at win.in/now",
    "you are pathetic", "u r such a loser", "you're a clown", "you are useless", "u fool",
]
INNOCENT = [
    "great shot!", "what a wicket", "class act", "hell of a catch", "Scunthorpe", "assassin", "passing the ball",
    "cocktail", "he is killing it", "bowlers will kill them with yorkers", "we will kill them in the next match",
    "pathetic batting today", "stupid rain again", "this is a joke of a pitch", "the umpire is blind", "dumb luck",
    "kill the over rate", "he hurt his hand", "what a stupid shot by Kohli", "ugly shot but four runs",
    "I hate this rain", "beat up the opposition!", "you are a legend", "you are brilliant",
    "Niki Lauda was a legend", "a chink in their armour", "lovely shot.in the gap", "nice one.me too",
    "trash talk is part of the game", "worst umpiring ever", "he killed that over", "get out!",
]


@pytest.mark.parametrize("text", ABUSIVE)
def test_abuse_is_refused(text):
    assert check(text) is not None, text


@pytest.mark.parametrize("text", INNOCENT)
def test_banter_and_ordinary_words_are_allowed(text):
    assert check(text) is None, text
