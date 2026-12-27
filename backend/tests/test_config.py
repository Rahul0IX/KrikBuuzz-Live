

def test_the_demo_tick_can_never_be_slower_than_three_seconds(monkeypatch):
    from app.config import MAX_TICK_MS, load_settings
    monkeypatch.setenv("SIM_TICK_MS", "8000")
    assert load_settings().tick_ms == MAX_TICK_MS == 3000
    monkeypatch.setenv("SIM_TICK_MS", "2000")
    assert load_settings().tick_ms == 2000
    monkeypatch.delenv("SIM_TICK_MS")
    assert load_settings().tick_ms == 2500
