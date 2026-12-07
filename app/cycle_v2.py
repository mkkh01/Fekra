"""
دورة التداول v2 — الطبقة التي تربط محرك المحاكاة الجديد بالبنية القائمة:
  VisionMarket (بيانات) → strategy_v2 (إشارات) → PaperEngine (تنفيذ)
  → db (تسجيل الصفقات) → notify (تيليغرام).

قواعد صارمة:
  • القرار على شمعة 15m *مكتملة* فقط. الشمعة الجارية تُقصى دائماً.
  • الإشارة تُقارن بـ signal_key لتجنب الدخول المكرر على نفس الشمعة.
  • كل خطأ في البيانات → رفض الصفقة، لا قرار عشوائي.
  • الحالة تُحفظ في DB بحيث يمكن إعادة تشغيل الخدمة دون فقدان الصفقات.
"""
from __future__ import annotations

import time
from typing import Optional

from app import config, db, notify
from app.market import VisionMarket
from app.paper_v2 import PaperEngine
from app.strategy_v2 import (
    SpotV2Config, evaluate_capitulation, trend_context, V2Trade,
)

SYSTEM = "SPOTV2"


# ─────────────────── بناء محرك من الصفر (بديل الاستراتيجية القديمة) ───────────────────
def build_engine(equity: float) -> PaperEngine:
    cfg = SpotV2Config(
        entry_drop_pct=config.V2_ENTRY_DROP,
        tp1_net=config.V2_TP1_NET,
        tp1_fraction=config.V2_TP1_FRACTION,
        stop_loss_pct=config.V2_SL_PCT,
        max_hold_bars=config.V2_MAX_HOLD,
        risk_per_trade=config.V2_RISK,
        max_concurrent=config.V2_MAX_CONCURRENT,
        max_daily_loss_pct=config.V2_DAILY_LOSS,
        daily_trade_cap=config.V2_DAILY_CAP,
        cooldown_minutes=config.V2_COOLDOWN,
        use_vol_filter=getattr(config, "V2_USE_VOL_FILTER", True),
        vol_filter_min=getattr(config, "V2_VOL_MIN_RANK", 0.5),
    )
    return PaperEngine(cfg, equity)


# ─────────────────── تحويل الصفقات المفتوحة في DB إلى المحرك ───────────────────
def hydrate(engine: PaperEngine):
    """يعيد بناء الصفقات المفتوحة من قاعدة البيانات بعد إعادة تشغيل الخدمة."""
    open_rows = db.q_all(
        "SELECT * FROM trades WHERE status IN ('OPEN','PARTIAL') AND system=%s",
        (SYSTEM,))
    # استعادة الصفقات المفتوحة يمنع مضاعفة الدخول بعد إعادة النشر
    for r in open_rows or []:
        t = V2Trade(
            symbol=r["symbol"], side=r["side"], entry_time_ms=int(
                r["entry_time"].timestamp() * 1000) if r.get("entry_time") else int(time.time() * 1000),
            entry_price=float(r["entry"]), entry_ref=float(r["entry"]),
            qty_total=float(r["qty"]), qty_leg1=float(r["qty"]) * engine.cfg.tp1_fraction,
            qty_leg2=float(r["qty"]) * (1 - engine.cfg.tp1_fraction),
            tp1_price=float(r["tp"]), sl_price=float(r["sl"]),
            risk_usd=float(r["sl"]) and engine.equity * engine.cfg.risk_per_trade or 0,
            tp1_net=engine.cfg.tp1_net, tp1_fraction=engine.cfg.tp1_fraction,
            max_hold_bars=engine.cfg.max_hold_bars,
            signal_key=r.get("signal_key") or "",
            status=r["status"],
        )
        if r["status"] == "PARTIAL":
            t.leg1_done = True
            t.be_armed = engine.cfg.breakeven_after_tp1
        engine.open_trades[t.symbol] = t
    return len(open_rows or [])


# ─────────────────── جلب شموع مكتملة فقط ───────────────────
def completed_klines(market: VisionMarket, symbol: str, limit: int = 320):
    """
    يجلب شموع 15m من VisionMarket (يعيد DataFrame بعمود open_time كـ datetime)
    ويقصي الشمعة الجارية — لا قرار أبداً على شمعة غير مغلقة.
    """
    import pandas as pd
    df = market.klines(symbol, "15m", limit=limit)
    if df is None or len(df) < 60:
        return None
    df = df.copy()
    for col in ("open", "high", "low", "close", "volume"):
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["open", "high", "low", "close"])
    # open_time قد يكون datetime أو أرقام ms — نوحّده إلى ms عددية
    if pd.api.types.is_datetime64_any_dtype(df["open_time"]):
        ot_ms = df["open_time"].astype("int64") // 10**6
    else:
        ot_ms = pd.to_numeric(df["open_time"], errors="coerce").astype("int64")
    now_ms = int(time.time() * 1000)
    keep = (ot_ms + 15 * 60 * 1000) <= now_ms      # اكتملت ومغلقة
    df = df.loc[keep].copy()
    df["open_time"] = ot_ms[keep].values
    return df.reset_index(drop=True) if len(df) >= 60 else None


# ─────────────────── فحص فرص الدخول ───────────────────
def scan_once(engine: PaperEngine, market: VisionMarket) -> dict:
    """يمسح كل الرموز مرة واحدة ويعيد ملخص ما حدث."""
    stats = dict(scanned=0, signals=0, opened=0, skipped={}, errors=[])
    for symbol in config.V2_SYMBOLS:
        try:
            df = completed_klines(market, symbol, limit=340)
            if df is None:
                stats["skipped"][symbol] = "no_data"
                continue
            stats["scanned"] += 1
            bull = trend_context(df, engine.cfg)
            sig = evaluate_capitulation(df, engine.cfg, bull)
            if not sig.ok:
                if sig.reason not in ("no_drop",):
                    stats["skipped"][symbol] = sig.reason
                continue
            stats["signals"] += 1
            key = f"{SYSTEM}:{symbol}:{int(df.iloc[-1]['open_time'])}"
            if db.q_one("SELECT 1 FROM trades WHERE signal_key=%s", (key,)):
                stats["skipped"][symbol] = "duplicate"
                continue
            now_px = market.price(symbol)
            if not now_px:
                stats["skipped"][symbol] = "no_price"
                continue
            # نتحقق أن السعر الحالي معقول مقارنة بالإشارة (حماية من فجوات)
            if abs(now_px / sig.entry_ref - 1) > 0.02:
                stats["skipped"][symbol] = "price_gap"
                continue
            bar_ts = int(time.time() * 1000)
            trade, why = engine.try_open(
                symbol, now_px, sig.tp1_price, sig.sl_price, key, bar_ts)
            if trade is None:
                stats["skipped"][symbol] = why
                continue
            tid = db.open_trade(
                system=SYSTEM, symbol=symbol, side=1,
                entry=trade.entry_price, qty=trade.qty_total,
                tp=trade.tp1_price, sl=trade.sl_price, leg="L1",
                hold_hours=trade.max_hold_bars * 0.25,
                reason_ar="ارتداد بعد هبوط حاد",
                signal_key=key, meta={"entry_ref": sig.entry_ref})
            trade.diag["db_id"] = tid
            stats["opened"] += 1
            _notify_open(trade, tid)
        except Exception as e:          # لا نوقف المسح أبداً بسبب رمز واحد
            stats["errors"].append(f"{symbol}: {type(e).__name__}: {e}")
    return stats


# ─────────────────── متابعة الصفقات المفتوحة ───────────────────
def monitor_once(engine: PaperEngine, market: VisionMarket) -> dict:
    """يقيّم كل صفقة مفتوحة مقابل آخر شمعة مكتملة، ثم يزامن مع DB."""
    out = dict(checked=0, closed=0, partial=0, errors=[])
    for symbol, t in list(engine.open_trades.items()):
        try:
            df = completed_klines(market, symbol, limit=4)
            if df is None:
                continue
            out["checked"] += 1
            last = df.iloc[-1]
            bar = (int(last["open_time"]), float(last["open"]), float(last["high"]),
                   float(last["low"]), float(last["close"]))
            was_partial = t.leg1_done
            closed = engine.on_bar(symbol, bar)
            if t.leg1_done and not was_partial:
                out["partial"] += 1
                _sync_partial(t)
            if closed and t.status == "CLOSED":
                out["closed"] += 1
                _sync_close(t)
        except Exception as e:
            out["errors"].append(f"{symbol}: {type(e).__name__}: {e}")
    return out


def _db_id(t: V2Trade) -> Optional[int]:
    return t.diag.get("db_id") if isinstance(t.diag, dict) else None


def _sync_partial(t: V2Trade):
    tid = _db_id(t)
    if tid:
        db.exec("UPDATE trades SET status='PARTIAL', leg='L1_done', sl=%s "
                "WHERE id=%s AND system=%s", (t.entry_price, tid, SYSTEM))
    try:
        notify.send_text(config.ADMIN_ID,
                         f"🎯 <b>{t.symbol}</b> — تحقق الهدف الجزئي (40%)\n"
                         f"صافي الشق الأول: +{t.tp1_net*100:.2f}% بعد العمولات\n"
                         f"وقف التعادل مُسلَّح: {t.entry_price:.6f}")
    except Exception:
        pass


def _sync_close(t: V2Trade):
    tid = _db_id(t)
    if tid:
        db.close_trade(
            tid, exit_price=t.exit_price_avg or t.entry_price,
            reason=t.reason or "CLOSED",
            net=round(t.net_pct, 6), r=round(t.net_pct / t.risk_usd, 4)
            if t.risk_usd else 0,
            fee=0.0)
    _notify_close(t)


def _notify_open(t: V2Trade, tid: Optional[int]):
    try:
        notify.send_text(
            config.ADMIN_ID,
            f"🚀 <b>فتح صفقة — CT SPOT v2</b>\n"
            f"العملة: <b>{t.symbol}</b>\n"
            f"الدخول: {t.entry_price:.6f}\n"
            f"الكمية: {t.qty_total:.6f} (~${t.qty_total*t.entry_price:.2f})\n"
            f"🎯 TP1 (40%): {t.tp1_price:.6f} — صافي +{t.tp1_net*100:.2f}%\n"
            f"🛡 SL (كارثة): {t.sl_price:.6f}\n"
            f"⏱ خروج زمني: {t.max_hold_bars*15/60:.0f} ساعة\n"
            f"#{tid if tid else '-'}")
    except Exception:
        pass


def _notify_close(t: V2Trade):
    arrow = "🟢" if t.net_usd > 0 else "🔴"
    try:
        notify.send_text(
            config.ADMIN_ID,
            f"{arrow} <b>إغلاق {t.symbol}</b> — {t.reason}\n"
            f"الصافي: {t.net_pct*100:+.3f}% (${t.net_usd:+.2f})\n"
            f"مدة الاحتفاظ: {t.bars_held*15} دقيقة")
    except Exception:
        pass
