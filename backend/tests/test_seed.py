"""Changing the demo match's length starts a fresh game instead of continuing the old one."""
from psycopg.types.json import Json

from app.engine import new_game_state


def match_row(sql):
    return sql("SELECT overs, current_game, last_seq, sim_state FROM matches WHERE id = 'demo'")[0]


def test_a_changed_match_length_starts_a_new_game_and_keeps_the_history(base_url, sql, second_instance):
    before = match_row(sql)
    try:
        # As if the demo ran as a 10-over match and was part-way through game 3.
        state = new_game_state(3) | {"over": 6, "runs": 41}
        sql("UPDATE matches SET overs = 10, last_seq = 40, current_game = 3, sim_state = %s WHERE id = 'demo'",
            (Json(state),))
        second_instance(redis=False, extra_env={"DEMO_OVERS": "20"})
        row = match_row(sql)
        assert row["overs"] == 20
        assert row["current_game"] == 4 and row["sim_state"]["game"] == 4
        assert row["sim_state"]["over"] == 0 and row["sim_state"]["runs"] == 0
        assert row["sim_state"]["batting_team"] == "B"      # teams alternate who bats first
        assert row["last_seq"] == 40                         # seq history is untouched

        # Starting again with the same length changes nothing.
        second_instance(redis=False, extra_env={"DEMO_OVERS": "20"})
        assert match_row(sql)["current_game"] == 4
    finally:
        sql("UPDATE matches SET overs = %s, last_seq = %s, current_game = %s, sim_state = %s WHERE id = 'demo'",
            (before["overs"], before["last_seq"], before["current_game"], Json(before["sim_state"])))
