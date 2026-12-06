"""
محاكي التنفيذ الورقي v2 — تنفيذ دقيق لصفقات Spot ثنائية الشقّين.

مبادئ التصميم:
  • لا تقييم قبل لحظة الدخول (حاجز زمني صريح).
  • عند لمس TP1 وSL في نفس الشمعة → الأسوأ (SL) — تحفّظ.
  • العمولة والانزلاق على كل جهة، وهدف TP1 الصافي محسوب بدقة.
  • وقف تعادل يُسلّح فقط بعد تنفيذ TP1 فعلياً.
  • خروج زمني إلزامي بعد max_hold_bars.
  • محاسبة نقدية دقيقة: كل شق يُضاف للنقد بسعر تنفيذه الصافي.

الدوال نقية (لا شبكة، لا قاعدة بيانات) → يسهل استبدال التنفيذ الورقي
بوسيط حقيقي لاحقاً دون تغيير المنطق.
"""
from __future__ import annotations

import datetime as _dt
from typing import Optional

from app.strategy_v2 import (
    V2Trade, SpotV2Config, entry_fill_price, exit_fill_price,
    tp_market_for_net, breakeven_market_price,
)

Bar = tuple[int, float, float, float, float]   # (open_time_ms, o, h, l, c)


class PaperEngine:
    def __init__(self, cfg: SpotV2Config, equity0: float = 100.0):
        self.cfg = cfg
        self.equity0 = float(equity0)
        self.cash = float(equity0)          # النقد الحر
        # قيمة المراكز بسعر التكلفة (تُحدَّث عند كل تنفيذ فعلي)
        self.open_trades: dict[str, V2Trade] = {}
        self.closed: list[V2Trade] = []
        self.day = ""
        self.day_start_equity = float(equity0)
        self.day_trades = 0
        self.halted = False
        self.halt_reason = ""
        self.last_entry_ms: dict[str, int] = {}

    # ── محاسبة ──
    @property
    def equity(self) -> float:
        """النقد الحر + تكلفة المراكز المفتوحة (بدون MTM — تحفّظ)."""
        return self.cash + sum(self._position_cost(t) for t in self.open_trades.values())

    @staticmethod
    def _position_cost(t: V2Trade) -> float:
        qty = t.qty_leg2 if t.leg1_done else t.qty_total
        return qty * t.entry_price

    # ── دورة اليوم ──
    def _roll_day(self, ts_ms: int):
        d = _dt.datetime.utcfromtimestamp(ts_ms / 1000).strftime("%Y-%m-%d")
        if d != self.day:
            self.day = d
            self.day_start_equity = self.equity
            self.day_trades = 0
            self.halted = False
            self.halt_reason = ""

    def _check_halt(self):
        if self.halted:
            return
        dd = self.equity / max(self.day_start_equity, 1e-9) - 1
        if dd <= -self.cfg.max_daily_loss_pct:
            self.halted, self.halt_reason = True, f"daily_loss {dd*100:.1f}%"
        elif self.day_trades >= self.cfg.daily_trade_cap:
            self.halted, self.halt_reason = True, "daily_trade_cap"

    def can_open(self, symbol: str, ts_ms: int) -> bool:
        if self.halted or symbol in self.open_trades:
            return False
        if len(self.open_trades) >= self.cfg.max_concurrent:
            return False
        last = self.last_entry_ms.get(symbol)
        if last is not None and ts_ms - last < self.cfg.cooldown_minutes * 60_000:
            return False
        return True

    # ── فتح ──
    def try_open(self, symbol: str, sig_ref: float, tp1_price: float,
                 sl_price: float, signal_key: str, bar_ts_ms: int
                 ) -> tuple[Optional[V2Trade], str]:
        self._roll_day(bar_ts_ms)
        self._check_halt()
        if not self.can_open(symbol, bar_ts_ms):
            why = ("halted:" + self.halt_reason if self.halted else
                   "already_open" if symbol in self.open_trades else
                   "max_concurrent" if len(self.open_trades) >= self.cfg.max_concurrent
                   else "cooldown")
            return None, why

        entry_fill = entry_fill_price(sig_ref)
        # ── الأسعار تُشتق من سعر التنفيذ الفعلي لا من مرجع الإشارة ──
        # (خلل سابق: هدف محسوب من الإغلاق قد يصبح دون سعر الدخول بعد الارتداد)
        sl_price = entry_fill * (1 - self.cfg.stop_loss_pct)
        tp1_price = tp_market_for_net(entry_fill, self.cfg.tp1_net)
        be_price = breakeven_market_price(entry_fill)
        per_unit_risk = entry_fill - sl_price
        if per_unit_risk <= 0:
            return None, "bad_sl"
        risk_usd = self.equity * self.cfg.risk_per_trade
        qty = min(risk_usd / per_unit_risk, self.cash * 0.95 / entry_fill)
        notional = qty * entry_fill
        if notional < 10.0:
            return None, "min_notional"

        t = V2Trade(
            symbol=symbol, side=1, entry_time_ms=bar_ts_ms,
            entry_price=entry_fill, entry_ref=sig_ref,
            qty_total=qty, qty_leg1=qty * self.cfg.tp1_fraction,
            qty_leg2=qty * (1 - self.cfg.tp1_fraction),
            tp1_price=tp1_price, sl_price=sl_price, be_price=be_price,
            risk_usd=risk_usd,
            tp1_net=self.cfg.tp1_net, tp1_fraction=self.cfg.tp1_fraction,
            max_hold_bars=self.cfg.max_hold_bars, signal_key=signal_key,
        )
        self.cash -= notional
        self.open_trades[symbol] = t
        self.last_entry_ms[symbol] = bar_ts_ms
        self.day_trades += 1
        return t, "opened"

    # ── معالجة شمعة لكل رمز ──
    def on_bar(self, symbol: str, bar: Bar) -> list[V2Trade]:
        t = self.open_trades.get(symbol)
        if t is None:
            return []
        ts, o, h, l, c = bar
        if ts <= t.entry_time_ms:
            return []
        # حماية حاسمة: نفس الشمعة تُفحص كل 10 ثوانٍ — تُحتسب مرة واحدة فقط
        if t.diag.get("last_bar_ts") == ts:
            return []
        t.diag["last_bar_ts"] = ts
        self._roll_day(ts)
        t.bars_held += 1

        if t.leg1_done:
            # مرحلة الإبحار
            if t.be_armed and l <= t.be_price:
                self._exit_leg2(t, t.be_price, ts, "TP1+BE")
                return [t]
            if t.bars_held >= t.max_hold_bars:
                self._exit_leg2(t, c, ts, "TP1+TIME")
                return [t]
            return []

        # مرحلة الشق الأول — الأسوأ أولاً
        if l <= t.sl_price:
            self._exit_all(t, t.sl_price, ts, "SL")
            return [t]
        if h >= t.tp1_price:
            self._exec_leg1(t, t.tp1_price, ts)
            if t.qty_leg2 <= 1e-12:
                self._exit_leg2_dummy(t, ts)   # اكتملت كل الكمية في TP1
                return [t]
            t.status = "PARTIAL"
        if t.bars_held >= t.max_hold_bars:
            if t.leg1_done:
                self._exit_leg2(t, c, ts, "TP1+TIME")
            else:
                self._exit_all(t, c, ts, "TIME")
            return [t]
        return []

    # ── التنفيذ ──
    def _exec_leg1(self, t: V2Trade, px: float, ts: int):
        fill = exit_fill_price(px)
        proceeds = t.qty_leg1 * fill
        self.cash += proceeds
        t.leg1_pnl = t.qty_leg1 * (fill - t.entry_price)
        t.leg1_done = True
        t.be_armed = self.cfg.breakeven_after_tp1
        t.exit_time_ms = ts
        if t.qty_leg2 <= 1e-12:
            t.status = "CLOSED"
            t.reason = "TP1"
            t.exit_price_avg = px
            self._finalize(t)

    def _exit_leg2(self, t: V2Trade, px: float, ts: int, reason: str):
        fill = exit_fill_price(px)
        self.cash += t.qty_leg2 * fill
        t.leg2_pnl = t.qty_leg2 * (fill - t.entry_price)
        t.exit_time_ms = ts
        t.exit_price_avg = px
        t.reason = reason
        t.status = "CLOSED"
        self._finalize(t)
        self._check_halt()

    def _exit_leg2_dummy(self, t: V2Trade, ts: int):
        t.leg2_pnl = 0.0
        t.reason = "TP1"
        t.status = "CLOSED"
        self._finalize(t)

    def _exit_all(self, t: V2Trade, px: float, ts: int, reason: str):
        fill = exit_fill_price(px)
        self.cash += t.qty_total * fill
        pnl = t.qty_total * (fill - t.entry_price)
        if t.leg1_done:
            t.leg1_pnl = 0.0
            t.leg2_pnl = pnl
        else:
            t.leg1_pnl = 0.0
            t.leg2_pnl = 0.0
            t.full_pnl = pnl
        t.exit_time_ms = ts
        t.exit_price_avg = px
        t.reason = reason
        t.status = "CLOSED"
        self._finalize(t)
        self._check_halt()

    def _finalize(self, t: V2Trade):
        self._check_halt()          # الخسائر المحققة قد تُفعّل الإيقاف اليومي فوراً
        notional = t.qty_total * t.entry_price
        pnl = getattr(t, "full_pnl", None)
        if pnl is None:
            pnl = getattr(t, "leg1_pnl", 0.0) + getattr(t, "leg2_pnl", 0.0)
        t.net_usd = pnl
        t.net_pct = pnl / notional if notional > 0 else 0.0
        self.open_trades.pop(t.symbol, None)
        self.closed.append(t)

    # ── تلخيص ──
    def summary(self) -> dict:
        n = len(self.closed)
        if n == 0:
            return dict(n=0, equity=self.equity, win_rate=0.0, net_usd=0.0,
                        profit_factor=0.0, max_dd_pct=0.0)
        wins = [t for t in self.closed if t.net_usd > 0]
        gl = -sum(t.net_usd for t in self.closed if t.net_usd <= 0)
        gp = sum(t.net_usd for t in wins)
        eq_curve, peak, maxdd = self.equity0, self.equity0, 0.0
        for t in sorted(self.closed, key=lambda x: x.exit_time_ms or 0):
            eq_curve += t.net_usd
            peak = max(peak, eq_curve)
            maxdd = min(maxdd, eq_curve / peak - 1)
        return dict(n=n, equity=self.equity, win_rate=len(wins) / n,
                    net_usd=sum(t.net_usd for t in self.closed),
                    profit_factor=(gp / gl) if gl > 1e-12 else float("inf"),
                    max_dd_pct=maxdd * 100)
