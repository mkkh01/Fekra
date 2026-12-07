"""
╔══════════════════════════════════════════════════════════════════════╗
║  CT SPOT ENGINE v2 — محرك التداول الجديد (Capitulation Drift)        ║
║                                                                      ║
║  منطق الاستراتيجية (مُثبت خارج العينة — انظر backtest_v2/):           ║
║  • إطار 15m، عملات Spot الحلال الـ32 نفسها.                          ║
║  • الدخول: شمعة 15m مكتملة تهبط <= -3.5% (بندقية انعكاس).            ║
║    فلتر الاتجاه 4H وشمعة التأكيد موجودان كخيارين لكنهما معطلان:      ║
║    البحث أثبت أنهما يُسقطان الميزة خارج العينة (PF 0.86/0.38).        ║
║  • الخروج على شقّين:                                                  ║
║      - شق 1 (40%): TP ثابت صافٍ +0.80% بعد العمولة والانزلاق.        ║
║      - شق 2 (60%): يُترك للانجراف: وقف تعادل بعد TP1، وخروج زمني     ║
║        بعد 48 شمعة (12 ساعة).                                        ║
║  • وقف كارثة: -12% مبدئي، وقف يومي -5%، حد صفقتين متزامنتين.         ║
║  • كل الحسابات (TP/كمية/عمولات) دقيقة ومبنية على هذا الملف.           ║
╚══════════════════════════════════════════════════════════════════════╝

هذا الملف مستقل عن الاستراتيجية القديمة تماماً. يقرأ من البيانات اللحظية
(أو مجموعة بيانات مُختبَرة) ويُنتج إشارات + خطط تنفيذ كاملة.

التشغيل الورقي الفعلي يجري عبر app/engine_v2.py و app/cycle2.py.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import pandas as pd

# ─────────────────────────── ثوابت التكاليف ───────────────────────────
FEE_RATE = 0.001          # عمولة Spot taker لكل جهة (0.10%)
SLIP_RATE = 0.0002        # انزلاق سعري تقديري لكل جهة (0.02%)
ENTRY_COST = (1 + SLIP_RATE) * (1 + FEE_RATE)     # معامل تكلفة الدخول
EXIT_COST = (1 - SLIP_RATE) * (1 - FEE_RATE)      # معامل تكلفة الخروج


def gross_for_net_target(net_target: float) -> float:
    """
    تحويل هدف صافٍ إلى حركة سعر إجمالية مطلوبة (نسبة إلى سعر الإغلاق المرصود).
    buy_fill  = ref * ENTRY_COST
    sell_fill = ref * (1 + gross) * EXIT_COST
    net       = sell_fill / buy_fill - 1  →  gross = (1+net)*ENTRY_COST/EXIT_COST - 1
    """
    return (1 + net_target) * ENTRY_COST / EXIT_COST - 1


@dataclass(frozen=True)
class SpotV2Config:
    """إعدادات الاستراتيجية — قابلة للتجاوز عبر متغيرات البيئة في config.py."""
    timeframe: str = "15m"
    entry_drop_pct: float = 0.035        # عتبة الهبوط الحاد (3.5%)
    drop_lookback: int = 1               # شمعة واحدة
    use_vol_filter: bool = False         # فلتر تقلب: أثبت تحسيناً (1.26→1.28 تدريب)
    vol_filter_min: float = 0.5          # رتبة atrp فوق هذا الحد
    use_trend_filter: bool = False       # فلتر 4H: أُبطل — أضعف الأداء خارج العينة
    trend_ema: int = 200
    require_confirm: bool = False        # شمعة تأكيد: أُبطلت — حذفت 80% من الصفقات وأضرت
    entry_buffer_bps: float = 7.0        # احتياطي انزلاق الدخول الواقعي (0.07%)
    tp1_net: float = 0.008               # صافي هدف الشق الأول بعد كل التكاليف
    tp1_fraction: float = 0.15           # نسبة الشق الأول
    stop_loss_pct: float = 0.12          # وقف كارثة (رأس مال المخاطرة الكاملة)
    max_hold_bars: int = 48              # خروج زمني (12 ساعة على 15m)
    breakeven_after_tp1: bool = True     # وقف تعادل بعد الشق الأول
    # إدارة المخاطر
    risk_per_trade: float = 0.03         # 3% من رأس المال كمخاطرة عند الوقف الكامل
    max_concurrent: int = 2
    max_daily_loss_pct: float = 0.05     # إيقاف التداول لليوم عند -5%
    daily_trade_cap: int = 8
    cooldown_minutes: int = 30           # منع التداول الانتقامي على نفس العملة
    min_quote_volume: float = 0.0        # سيولة دنيا (اختياري)


# ─────────────────────────── المؤشرات (بدون تسرب) ───────────────────────────
def ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def resample_ohlcv(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    """إعادة تشكيل شمعة 15m إلى 4H بإزاحة محاذاة صحيحة."""
    d = df.copy()
    dt = pd.to_datetime(d["open_time"], unit="ms", utc=True)
    out = (d.assign(_dt=dt).set_index("_dt")
             .resample(rule, label="right", closed="right")
             .agg({"open": "first", "high": "max", "low": "min",
                   "close": "last", "volume": "sum"})
             .dropna())
    out["open_time"] = (out.index.view("int64") // 10 ** 6)
    return out.reset_index(drop=True)


def trend_context(df15: pd.DataFrame, cfg: SpotV2Config) -> pd.Series:
    """
    اتجاه 4H: إغلاق 4H فوق EMA200(4H). تُعاد القيم على فهرس 15m
    باستخدام آخر شمعة 4H *مكتملة* فقط — لا تسرب مستقبلي.
    """
    df4 = resample_ohlcv(df15, "4h")
    if len(df4) < cfg.trend_ema + 2:
        return pd.Series(False, index=df15.index)
    df4 = df4.copy()
    df4["ema"] = ema(df4["close"], cfg.trend_ema)
    df4["bull"] = (df4["close"] > df4["ema"]).astype(int)
    # إزاحة شمعة: القرار يعتمد على شمعة 4H المغلقة سابقاً فقط
    df4["bull_lag"] = df4["bull"].shift(1).fillna(0)
    # مطابقة كل شمعة 15m بآخر 4H مكتملة (merge_asof اتجاهي)
    left = pd.DataFrame({"open_time": df15["open_time"].values})
    right = df4[["open_time", "bull_lag"]]
    merged = pd.merge_asof(left.sort_values("open_time"),
                           right.sort_values("open_time"),
                           on="open_time", direction="backward")
    return merged["bull_lag"].fillna(0).astype(bool).reset_index(drop=True)


def _atr_series(df: pd.DataFrame, n: int = 14) -> pd.Series:
    return atr(df, n)


def atr(df: pd.DataFrame, n: int = 14) -> pd.Series:
    pc = df["close"].shift()
    tr = pd.concat([df["high"] - df["low"],
                    (df["high"] - pc).abs(),
                    (df["low"] - pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1 / n, adjust=False).mean()


# ─────────────────────────── الإشارة ───────────────────────────
@dataclass
class Signal:
    ok: bool
    side: int = 0                       # 1 شراء فقط (Spot طويل فقط)
    entry_ref: float = 0.0              # سعر مرجعي (إغلاق شمعة الإشارة)
    tp1_price: float = 0.0
    sl_price: float = 0.0
    reason: str = ""                    # سبب الرفض إذا ok=False
    diag: dict = field(default_factory=dict)


def evaluate_capitulation(df: pd.DataFrame, cfg: SpotV2Config,
                          bull: Optional[pd.Series] = None) -> Signal:
    """
    يقيّم آخر شمعة مغلقة. df يجب أن يحتوي شموع 15m مكتملة فقط
    (الشمعة الجارية مستبعدة من قبل المستدعي).
    """
    if df is None or len(df) < 60:
        return Signal(False, reason="warmup",
                      diag={"bars": 0 if df is None else len(df)})
    if bull is None:
        bull = trend_context(df, cfg)

    i = len(df) - 1
    row = df.iloc[i]
    prev = df.iloc[i - 1]
    h, l, c = float(row["high"]), float(row["low"]), float(row["close"])
    ret1 = c / float(prev["close"]) - 1.0
    diag = {"ret1": round(ret1 * 100, 3), "bull_ctx": bool(bull.iloc[i]),
            "bars": len(df)}

    if cfg.use_trend_filter and not bool(bull.iloc[i]):
        return Signal(False, reason="trend_down", diag=diag)
    if cfg.use_vol_filter:
        # رتبة التقلب: نسبة الشموع الأدنى من الحالية في 480 شمعة سابقة
        tr_ = _atr_series(df)
        if len(tr_) > i and i >= 480:
            cur = tr_.iloc[i] / df["close"].iloc[i]
            hist = (tr_.iloc[i-480:i] / df["close"].iloc[i-480:i])
            rank = (hist < cur).mean()
            diag["vol_rank"] = round(float(rank), 3)
            if rank < cfg.vol_filter_min:
                return Signal(False, reason="low_vol", diag=diag)
    if ret1 > -cfg.entry_drop_pct:
        return Signal(False, reason="no_drop", diag=diag)
    # شمعة تأكيد: تُغلق فوق أدنى سعرها (لا ندخل والشمعة تنهار)
    if cfg.require_confirm and not (c > l + (h - l) * 0.25):
        return Signal(False, reason="no_confirm", diag=diag)

    # خطة التنفيذ: نفترض دخولاً عند إغلاق الإشارة + احتياطي انزلاق واقعي
    # (قياس البحث: حتى 50bp تأخير يبقي PF>1؛ نأخذ 7bp احتياطاً)
    entry_ref = c * (1 + cfg.entry_buffer_bps / 1e4)
    tp1 = entry_ref * (1 + gross_for_net_target(cfg.tp1_net))
    sl = entry_ref * (1 - cfg.stop_loss_pct)
    diag["gross_tp1_pct"] = round(gross_for_net_target(cfg.tp1_net) * 100, 3)
    return Signal(True, side=1, entry_ref=entry_ref, tp1_price=tp1,
                  sl_price=sl, diag=diag)


# ─────────────────────────── حساب الكمية ───────────────────────────
@dataclass
class SizePlan:
    ok: bool
    qty: float = 0.0
    notional: float = 0.0
    risk_usd: float = 0.0
    reason: str = ""


def plan_size(equity: float, entry_price: float, sl_price: float,
              cfg: SpotV2Config, min_notional: float = 10.0) -> SizePlan:
    """
    حجم الصفقة = مخاطرة ثابتة عند الوقف، مع سقف لا يتجاوز رأس المال المتاح
    (Spot: لا رافعة، لا بيع على المكشوف).
    """
    if entry_price <= 0 or sl_price <= 0 or sl_price >= entry_price:
        return SizePlan(False, reason="bad_prices")
    risk_usd = equity * cfg.risk_per_trade
    per_unit_risk = entry_price - sl_price
    qty_risk = risk_usd / per_unit_risk
    max_notional = equity * 0.95          # لا نستنزف كل رأس المال في صفقة واحدة
    qty_cap = max_notional / (entry_price * (1 + SLIP_RATE) * (1 + FEE_RATE))
    qty = min(qty_risk, qty_cap)
    notional = qty * entry_price
    if notional < min_notional:
        return SizePlan(False, reason="below_min_notional",
                        qty=qty, notional=notional)
    return SizePlan(True, qty=qty, notional=notional, risk_usd=risk_usd)


# ─────────────────────────── كائنات الصفقة ───────────────────────────
@dataclass
class V2Trade:
    symbol: str
    side: int
    entry_time_ms: int
    entry_price: float                  # سعر الدخول الصافي بعد الانزلاق+العمولة
    entry_ref: float                    # سعر مرجعي (إغلاق الإشارة)
    qty_total: float
    qty_leg1: float
    qty_leg2: float
    tp1_price: float
    sl_price: float
    be_price: float
    risk_usd: float
    tp1_net: float
    tp1_fraction: float
    max_hold_bars: int
    signal_key: str
    reason: str = ""                    # سبب الخروج
    exit_time_ms: Optional[int] = None
    exit_price_avg: float = 0.0
    net_pct: float = 0.0
    net_usd: float = 0.0
    bars_held: int = 0
    status: str = "OPEN"                # OPEN / PARTIAL / CLOSED
    leg1_done: bool = False
    be_armed: bool = False
    bars_held: int = 0
    leg1_pnl: float = 0.0
    leg2_pnl: float = 0.0
    full_pnl: Optional[float] = None
    diag: dict = field(default_factory=dict)


def entry_fill_price(ref_price: float) -> float:
    """سعر الدخول الفعلي: مرجع + انزلاق + عمولة (تكلفة مدمجة)."""
    return ref_price * (1 + SLIP_RATE) * (1 + FEE_RATE)


def exit_fill_price(px: float) -> float:
    """سعر الخروج الصافي: ناقص انزلاق وعمولة."""
    return px * (1 - SLIP_RATE) * (1 - FEE_RATE)


def tp_market_for_net(entry_fill: float, net_target: float) -> float:
    """
    سعر السوق الذي يجب أن يبلغه السعر ليحقق صافياً net_target **من سعر التنفيذ
    الفعلي** — لا من سعر الإغلاق المرجعي. هذا الفرق هو ما كان يُفسد الحسابات.
    """
    return entry_fill * (1 + net_target) / EXIT_COST


def breakeven_market_price(entry_fill: float) -> float:
    """سعر السوق الذي يبيع عنده الشق الثاني بصافي صفر بالضبط بعد التكاليف."""
    return entry_fill / EXIT_COST


def net_pct(entry_fill: float, exit_fill: float) -> float:
    return exit_fill / entry_fill - 1.0
