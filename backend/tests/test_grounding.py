"""The grounding check: nothing in a text may be new, and a fan's own question is not evidence."""
import pytest

from app.grounding import check

FACTS = '{"batters":[{"name":"R. Verma","runs":12,"ballsFaced":9}],"team":"Jaipur Jaguars"}'


@pytest.mark.parametrize("text", [
    "R. Verma has 12 runs off 9 balls.",
    "Currently, R. Verma leads with 12 runs.",
    "Jaipur Jaguars are batting; the top scorer is R. Verma.",
])
def test_a_text_made_only_of_the_facts_passes(text):
    assert check(text, FACTS, strict=True) is None


def test_a_number_in_the_question_is_not_evidence():
    # "Did Verma score 100?" puts 100 and Verma in the question; only the data may back an answer.
    assert check("Yes, R. Verma scored 100.", FACTS, strict=True) is not None
    assert check("Yes, R. Verma scored 100.", FACTS + " Did Verma score 100?") is None  # the old, leaky way


def test_a_name_at_the_start_of_a_sentence_is_checked_for_answers():
    assert check("Kohli is on 12.", FACTS, strict=True) is not None
    assert "Kohli" in check("Kohli is on 12.", FACTS, strict=True)
    assert check("Kohli is on 12.", FACTS) is None        # commentary keeps the looser start-of-sentence rule


@pytest.mark.parametrize("text", [
    "R. Verma played a brilliant century.",
    "R. Verma has fifty runs.",
    "R. Verma was out for a duck.",
    "R. Verma got a hat-trick.",
    "Two wickets fell.",
])
def test_spelled_out_numbers_and_milestones_are_not_free(text):
    assert check(text, FACTS, strict=True) is not None


def test_a_milestone_is_fine_when_the_facts_say_it():
    assert check("R. Verma reached a century.", FACTS + " century", strict=True) is None
    assert check("R. Verma has twelve runs.", FACTS, strict=True) is None
