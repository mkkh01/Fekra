"""اختبارات زر فحص النظام: حالة سليمة، حالة مشاكل، وحدود طول رسالة تيليغرام."""
import time
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from app import config, diagnostics as dg


class _Resp:
    def __init__(self, data, headers=None):
        self._d = data
        self.headers = headers or {"x-mbx-used-weight-1m": "12"}

    def json(self):
        return self._d


@pytest.fixture
def healthy(monkeypatch):
    now = datetime.now(timezone.utc)
    syms = list(config.SNIPER_SYMBOLS)
    monkeypatch.setattr(dg.VisionMarket, "_get",
                        lambda self, path, **k: _Resp({"serverTime": int(time.time() * 1000)}))
    monkeypatch.setattr(dg.VisionMarket, "prices", lambda self, s: {x: 1.0 for x in s})
    monkeypatch.setattr(dg.VisionMarket, "klines", lambda self, s, i, l: pd.DataFrame(
        {"open_time": [pd.Timestamp(now.replace(minute=(now.minute // 15) * 15, second=0, microsecond=0))]}))
    monkeypatch.setattr(dg.VisionMarket, "_cooldown_until", 0.0)
    monkeypatch.setattr(dg.db, "health", lambda: True)
    monkeypatch.setattr(dg.db, "schema_ok", lambda: True)
    monkeypatch.setattr(dg.db, "q_all", lambda *a, **k: [])
    monkeypatch.setattr(dg.db, "realized_equity", lambda: 100.4)
    monkeypatch.setattr(dg.db, "get_state", lambda k, d=None: "")
    monkeypatch.setattr(dg.db, "open_positions", lambda: [])
    monkeypatch.setattr(dg.db, "last_cycle", lambda: {
        "id": 1500, "ended_at": now - timedelta(seconds=10), "duration_ms": 9000,
        "scanned_day": len(syms), "errors": "[]"})
    monkeypatch.setattr(dg.cache, "mode", "redis")
    monkeypatch.setattr(dg.cache, "ping", lambda: True)
    monkeypatch.setattr(dg.notify, "_api", lambda m, p, timeout=15: (True, {
        "ok": True, "result": {"url": "https://x/webhook", "pending_update_count": 0}}))
    monkeypatch.setattr(config, "BOT_TOKEN", "t")
    monkeypatch.setattr(config, "RUN_SCHEDULER", True)
    monkeypatch.setattr(config, "LIVE_TRADING", False)
    dg.heartbeat(dg.HB_SCHEDULER)
    dg.heartbeat(dg.HB_MONITOR)
    dg.heartbeat(dg.BOOT_TS)
    return now


def test_all_healthy_reports_no_problems(healthy):
    res = dg.run_checks()
    bad = [r for r in res if r.level != dg.OK]
    assert not bad, bad
    text = dg.render(res)
    assert "لا توجد أي مشاكل" in text
    assert "المشاكل المكتشفة" not in text
    assert len(text) <= 4000


def test_problems_are_listed_with_fixes(healthy, monkeypatch):
    monkeypatch.setattr(dg.db, "last_cycle", lambda: {
        "id": 9, "ended_at": healthy - timedelta(minutes=30), "duration_ms": 9000,
        "scanned_day": 0, "errors": '["binance: timeout"]'})
    monkeypatch.setattr(dg.cache, "mode", "memory")
    monkeypatch.setattr(dg.db, "open_positions", lambda: [
        {"symbol": "BTCUSDT", "system": "SNIPER", "tp": 0, "sl": 0,
         "entry_time": healthy, "hold_hours": 24}])
    monkeypatch.setattr(config, "LIVE_TRADING", True)
    monkeypatch.setattr(config, "BINANCE_API_KEY", "")
    res = dg.run_checks()
    names = {r.name: r.level for r in res}
    assert names["آخر دورة"] == dg.FAIL
    assert names["تغطية الفحص"] == dg.FAIL
    assert names["Redis"] == dg.WARN
    assert names["سلامة الأهداف"] == dg.FAIL
    assert names["مفاتيح API"] == dg.FAIL
    text = dg.render(res)
    assert "مشكلة تحتاج تدخّل" in text
    assert "المشاكل المكتشفة" in text and "💡" in text
    assert len(text) <= 4000


def test_binance_cooldown_is_fail(healthy, monkeypatch):
    monkeypatch.setattr(dg.VisionMarket, "_cooldown_until", time.time() + 120)
    res = dg.check_binance()
    assert res[0].level == dg.FAIL and "cooldown" in res[0].detail


def test_keyboard_has_diag_button():
    from app.notify import KEYBOARD
    datas = [b["callback_data"] for row in KEYBOARD["inline_keyboard"] for b in row]
    assert "diag" in datas
