"""
اختبارات محرك v2 — تحرس كل السلوكيات الحرجة التي قد تتراجع.
كل اختبار يفشل إذا انحرف المحرك عن المطلوب، وليست اختبارات "شكلية".
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.strategy_v2 import (
    SpotV2Config, gross_for_net_target, entry_fill_price, exit_fill_price,
    evaluate_capitulation, trend_context,
)
from app.paper_v2 import PaperEngine

T0 = 1_700_000_000_000          # ms
BAR = 15 * 60 * 1000            # 15m


def mk_engine(equity=100.0, **over):
    cfg = SpotV2Config(**over)
    return cfg, PaperEngine(cfg, equity)


def open_trade(e: PaperEngine, ref=100.0, sl=88.0, ts=T0 + BAR):
    tp1 = ref * (1 + gross_for_net_target(e.cfg.tp1_net))
    t, why = e.try_open("TESTUSDT", ref, tp1, sl, "k", ts)
    assert why == "opened", why
    return t


# ────────────── 1) رياضيات الهدف الصافي ──────────────
@pytest.mark.parametrize("target", [0.003, 0.005, 0.008])
def test_net_target_is_exact_after_all_costs(target):
    ref = 100.0
    tp = ref * (1 + gross_for_net_target(target))
    net = exit_fill_price(tp) / entry_fill_price(ref) - 1
    assert net == pytest.approx(target, abs=1e-12)


# ────────────── 1b) الأسعار تُشتق من التنفيذ لا من الإغلاق ──────────────
def test_tp1_is_net_profitable_from_actual_fill():
    """الخلل السابق: TP1 محسوب من الإغلاق يصبح < سعر الدخول بعد الارتداد."""
    cfg, e = mk_engine()
    t = open_trade(e)
    realized_net = exit_fill_price(t.tp1_price) / t.entry_price - 1
    assert realized_net == pytest.approx(cfg.tp1_net, abs=1e-12)
    # وقف التعادل يجب أن يكون فوق سعر الدخول بتكلفتي التداول
    assert t.be_price > t.entry_price
    # وصفقة التسوية عند be_price لا تخسر
    be_net = exit_fill_price(t.be_price) / t.entry_price - 1
    assert abs(be_net) < 1e-12


# ────────────── 2) لا تقييم قبل الدخول ──────────────
def test_no_evaluation_before_entry_time():
    cfg, e = mk_engine()
    t = open_trade(e)
    # شمعة سابقة للدخول تلمس SL — يجب ألا تُغلق
    e.on_bar("TESTUSDT", (T0 - BAR, 100, 100, 50, 50))
    assert t.status != "CLOSED"
    # شمعة بنفس لحظة الدخول — يجب تجاهلها أيضاً
    e.on_bar("TESTUSDT", (T0, 100, 100, 50, 50))
    assert t.status != "CLOSED"


# ────────────── 3) الأسوأ عند لمس TP1 وSL معاً ──────────────
def test_worst_case_when_both_touched():
    cfg, e = mk_engine()
    t = open_trade(e)
    tp1 = t.tp1_price
    # شمعة واحدة تلمس الهدف والوقف
    e.on_bar("TESTUSDT", (T0 + 2 * BAR, 100, tp1 + 1, 80, 95))
    assert t.reason == "SL"
    assert t.net_usd < 0, "لمس الاثنين يجب أن يُحسب كوقف"


# ────────────── 4) توزيع الشقين بدقة ──────────────
def test_partial_tp_split():
    cfg, e = mk_engine(tp1_fraction=0.4)
    t = open_trade(e)
    e.on_bar("TESTUSDT", (T0 + 2 * BAR, 100, t.tp1_price + 0.5, 99, 100.5))
    assert t.leg1_done and t.status == "PARTIAL"
    assert t.qty_leg1 == pytest.approx(t.qty_total * 0.4)
    assert t.qty_leg2 == pytest.approx(t.qty_total * 0.6)
    # ربح الشق الأول يجب أن يكون 40% * 0.8% من المركز (تقريباً)
    assert t.leg1_pnl / (t.qty_total * t.entry_price) == pytest.approx(
        0.4 * 0.008, abs=2e-4)


# ────────────── 5) وقف التعادل بعد TP1 ──────────────
def test_breakeven_after_tp1():
    cfg, e = mk_engine()
    t = open_trade(e)
    e.on_bar("TESTUSDT", (T0 + 2 * BAR, 100, t.tp1_price + 0.2, 99, 100.4))
    assert t.be_armed
    # عودة السعر لمستوى الدخول → إغلاق عند التعادل (+ربح الشق الأول فقط)
    e.on_bar("TESTUSDT", (T0 + 3 * BAR, 100.3, 100.3, t.entry_price - 0.5, 99))
    assert t.status == "CLOSED" and t.reason == "TP1+BE"
    assert t.net_usd > 0, "وقف التعادل بعد TP1 يجب أن يترك ربحاً موجباً"


# ────────────── 5b) نفس الشمعة لا تُحتسب مرتين ──────────────
def test_same_bar_not_double_counted():
    """المراقب يستدعي on_bar كل 10 ثوانٍ — يجب أن تُحتسب الشمعة مرة واحدة."""
    cfg, e = mk_engine(max_hold_bars=10)
    t = open_trade(e)
    bar = (T0 + 2 * BAR, 100.0, 100.3, 99.8, 100.0)
    for _ in range(90):                 # 15 دقيقة من الاستدعاءات على نفس الشمعة
        e.on_bar("TESTUSDT", bar)
    assert t.bars_held == 1, "الشمعة الواحدة يجب أن تُحتسب مرة واحدة فقط"
    assert t.status == "OPEN", "يجب ألا تنتهي الصفقة بسبب عدّ خاطئ"


# ────────────── 6) الخروج الزمني إلزامي ──────────────
def test_time_exit_forced():
    cfg, e = mk_engine(max_hold_bars=3)
    t = open_trade(e)
    flat = (100.0, 100.1, 99.9, 100.0)
    for k in range(1, 5):
        e.on_bar("TESTUSDT", (T0 + k * BAR, *flat))
    assert t.status == "CLOSED" and t.reason == "TIME"


# ────────────── 7) قيود المخاطرة ──────────────
def test_max_concurrent_enforced():
    cfg, e = mk_engine(max_concurrent=1)
    open_trade(e)
    tp1 = 100 * (1 + gross_for_net_target(cfg.tp1_net))
    t2, why = e.try_open("OTHERUSDT", 100, tp1, 88, "k2", T0 + 10)
    assert t2 is None and why == "max_concurrent"


def test_cooldown_blocks_repeat_entry():
    cfg, e = mk_engine(cooldown_minutes=30)
    t = open_trade(e)                       # دخول عند T0+BAR
    # شمعة +15 دقيقة تلمس TP1 ثم شمعة تُغلق الشق الثاني
    e.on_bar("TESTUSDT", (T0 + 2 * BAR, 100, t.tp1_price + 1, 99, 101))
    e.on_bar("TESTUSDT", (T0 + 3 * BAR, 101, 101.1, t.entry_price - 1, 100))
    assert t.status == "CLOSED"
    tp1 = 100 * (1 + gross_for_net_target(cfg.tp1_net))
    # 45 دقيقة فقط منذ الدخول < cooldown 30 دقيقة؟ لا: 45>30، لذا نختبر داخل النافذة
    t2, why = e.try_open("TESTUSDT", 100, tp1, 88, "k3", T0 + 2 * BAR)
    assert t2 is None and why == "cooldown"


def test_daily_loss_halt():
    cfg, e = mk_engine(max_daily_loss_pct=0.05, risk_per_trade=0.03)
    # صفقتان خاسرتان على -12% ≈ -3% لكل منهما → يتجاوز -5%
    for i in range(2):
        sym = f"S{i}USDT"
        ts = T0 + BAR + i * 2 * BAR
        tp1 = 100 * (1 + gross_for_net_target(cfg.tp1_net))
        t, why = e.try_open(sym, 100.0, tp1, 88.0, f"k{i}", ts)
        assert why == "opened", why
        e.on_bar(sym, (ts + BAR, 100, 100, 85, 86))   # يلامس SL=88
    assert e.halted
    tp1 = 100 * (1 + gross_for_net_target(cfg.tp1_net))
    t3, why = e.try_open("NEWUSDT", 100, tp1, 88, "k9", T0 + 3 * BAR)  # نفس اليوم
    assert t3 is None and "halted" in why


def test_size_never_exceeds_cash():
    cfg, e = mk_engine(equity=100.0)
    # SL قريب جداً → المخاطرة تسمح بكمية ضخمة، لكن السقف النقدي يمنع
    t = open_trade(e, ref=100.0, sl=99.0)
    assert t.qty_total * t.entry_price <= 100.0 * 0.95 + 1e-6


# ────────────── 8) محاسبة النقد ──────────────
def test_cash_conservation_tp1_be():
    cfg, e = mk_engine()
    t = open_trade(e)
    cash_after_open = e.cash
    e.on_bar("TESTUSDT", (T0 + 2 * BAR, 100, t.tp1_price + 0.5, 99, 100.5))
    assert e.cash > cash_after_open      # عاد جزء من العائدات
    e.on_bar("TESTUSDT", (T0 + 3 * BAR, 100.4, 100.5, t.entry_price - 1, 99.5))
    assert t.status == "CLOSED"
    # لا يجب أن يكون النقد أكثر من الرصيد الافتراضي + الربح المسجّل
    assert e.cash == pytest.approx(100.0 + t.net_usd, abs=0.2)


def test_equity_accounts_open_positions():
    cfg, e = mk_engine()
    eq0 = e.equity
    open_trade(e)
    assert e.equity == pytest.approx(eq0, abs=0.01)


# ────────────── 9) منطق الإشارة ──────────────
def _df_with_drop(drop_pct, n=300, base=100.0, up=True):
    ts = T0 - n * BAR
    rows = []
    price = base
    for i in range(n):
        o = price
        price = price * 1.0002 if up else price * 0.9998
        rows.append(dict(open_time=ts + i * BAR, open=o,
                         high=max(o, price) * 1.0005,
                         low=min(o, price) * 0.9995,
                         close=price, volume=1000.0))
    # الشمعة الأخيرة: هبوط حاد مع إغلاق فوق الربع الأدنى
    last = rows[-1]
    o = last["close"]
    c = o * (1 - drop_pct)
    revival = c * 1.008   # إغلاق فوق 25% من نطاق الشمعة
    rows.append(dict(open_time=last["open_time"] + BAR, open=o,
                     high=revival * 1.001, low=c * 0.999,
                     close=revival, volume=3000.0))
    return pd.DataFrame(rows)


def test_signal_fires_on_capitulation_in_uptrend():
    cfg = SpotV2Config()
    df = _df_with_drop(0.05)
    bull = pd.Series(True, index=df.index)
    sig = evaluate_capitulation(df, cfg, bull)
    assert sig.ok and sig.side == 1
    assert sig.tp1_price > sig.entry_ref > sig.sl_price


def test_signal_blocked_in_downtrend():
    cfg = SpotV2Config(use_trend_filter=True)
    df = _df_with_drop(0.05)
    bull = pd.Series(False, index=df.index)
    sig = evaluate_capitulation(df, cfg, bull)
    assert not sig.ok and sig.reason == "trend_down"
    assert sig.reason != ""


def test_signal_blocked_on_small_drop():
    cfg = SpotV2Config()
    df = _df_with_drop(0.01)
    bull = pd.Series(True, index=df.index)
    sig = evaluate_capitulation(df, cfg, bull)
    assert not sig.ok and sig.reason == "no_drop"


# ────────────── 10) trend_context لا يتسرب مستقبلاً ──────────────
def test_trend_context_no_lookahead():
    cfg = SpotV2Config()
    n = 1200
    ts = T0 - n * BAR
    rng = np.random.default_rng(3)
    price = 100.0
    rows = []
    for i in range(n):
        price *= 1 + rng.normal(0.0005, 0.01)
        rows.append(dict(open_time=ts + i * BAR, open=price, high=price * 1.01,
                         low=price * 0.99, close=price, volume=500.0))
    df = pd.DataFrame(rows)
    bull_full = trend_context(df, cfg)
    # حذف آخر 8 شموع يجب ألا يغيّر قيم الشموع الأخيرة المتبقية
    df_cut = df.iloc[:-8]
    bull_cut = trend_context(df_cut, cfg)
    assert bull_cut.iloc[:-1].equals(bull_full.iloc[:len(df_cut) - 1])
