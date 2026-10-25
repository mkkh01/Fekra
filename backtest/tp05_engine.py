"""
محرك باك تست سريع (numba) لاستراتيجية SNIPER بهدف TP = 0.5%.

* البيانات: شموع 15m الكاملة من أرشيف بينانس الرسمي (حتى 9 سنوات) — download_history.py
* المنطق مطابق لـ app.strategy.sniper_scan_debug:
    شراء: low < BB_lower  &  RSI7 < ov  &  close >= EMA200*0.99 (اختياري)  &  شمعة خضراء  &  حجم >= k*SMA20
    بيع : high > BB_upper &  RSI7 > 100-ov & close <= EMA200*1.01 (اختياري) &  شمعة حمراء  &  حجم >= k*SMA20
* الدخول: سعر إغلاق شمعة الإشارة + انزلاق سلبي (مثل التنفيذ الحي بعد الإغلاق مباشرة).
* الخروج: أول شمعة تلمس TP أو SL. إذا لمست الاثنين في نفس الشمعة → نحسبها خسارة (أسوأ حالة).
* صفقة واحدة لكل عملة في نفس الوقت، وحد 4 صفقات متزامنة على مستوى المحفظة.
* اختياري: إغلاق زمني بعد max_hold شمعة بسعر الإغلاق.
"""
import numpy as np
import pandas as pd
from numba import njit
from pathlib import Path

DATA = Path("/home/user/.cache/klines15m")


def load(sym):
    z = np.load(DATA / f"{sym}.npz")
    return {k: z[k] for k in ("t", "o", "h", "l", "c", "v")}


def rsi_wilder(c, n=7):
    d = np.diff(c, prepend=c[0])
    g = pd.Series(np.where(d > 0, d, 0.0)).ewm(alpha=1 / n, adjust=False).mean().to_numpy()
    l = pd.Series(np.where(d < 0, -d, 0.0)).ewm(alpha=1 / n, adjust=False).mean().to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        r = 100 - 100 / (1 + g / l)
    return np.nan_to_num(r, nan=50.0)


def indicators(d):
    c = d["c"]; s = pd.Series(c)
    ind = dict(
        sma20=s.rolling(20).mean().to_numpy(),
        sd20=s.rolling(20).std().to_numpy(),
        rsi7=rsi_wilder(c, 7),
        ema200=s.ewm(span=200, adjust=False).mean().to_numpy(),
        vsma=pd.Series(d["v"]).rolling(20).mean().to_numpy(),
    )
    return ind


def signals(d, ind, bb=2.8, ov=18.0, vol=1.15, trend=True, confirm=True, long_only=False):
    c, o, h, l, v = d["c"], d["o"], d["h"], d["l"], d["v"]
    lo = ind["sma20"] - bb * ind["sd20"]; up = ind["sma20"] + bb * ind["sd20"]
    r = ind["rsi7"]; e = ind["ema200"]
    with np.errstate(invalid="ignore"):
        vok = v >= vol * ind["vsma"] if vol > 0 else np.ones(c.size, bool)
        L = (l < lo) & (r < ov) & vok
        S = (h > up) & (r > 100 - ov) & vok
        if trend:
            L &= c >= e * 0.99
            S &= c <= e * 1.01
        if confirm:
            L &= c > o
            S &= c < o
    sig = np.zeros(c.size, np.int8)
    sig[L] = 1
    if not long_only:
        sig[S & ~L] = -1
    sig[:250] = 0
    return sig


@njit(cache=True)
def _sim(sig, c, h, l, tp, sl, slip, max_hold):
    n = c.size
    ent_i = np.empty(n, np.int64); ex_i = np.empty(n, np.int64)
    side = np.empty(n, np.int8); ret = np.empty(n, np.float64); kind = np.empty(n, np.int8)
    k = 0; i = 0
    while i < n - 1:
        s = sig[i]
        if s == 0:
            i += 1
            continue
        px = c[i] * (1.0 + s * slip)               # دخول بسعر أسوأ قليلاً
        tpp = px * (1.0 + s * tp); slp = px * (1.0 - s * sl)
        res = 0; j = i + 1; r = 0.0
        last = n - 1 if max_hold <= 0 else min(n - 1, i + max_hold)
        while j <= last:
            if s == 1:
                hit_sl = l[j] <= slp; hit_tp = h[j] >= tpp
            else:
                hit_sl = h[j] >= slp; hit_tp = l[j] <= tpp
            if hit_sl:
                res = 2; r = -sl; break
            if hit_tp:
                res = 1; r = tp; break
            j += 1
        if res == 0:
            if max_hold > 0 and j > last and last < n - 1:
                j = last; res = 3
                xp = c[j] * (1.0 - s * slip)
                r = s * (xp - px) / px
            else:
                break                               # الصفقة ما زالت مفتوحة في نهاية البيانات
        ent_i[k] = i; ex_i[k] = j; side[k] = s; ret[k] = r; kind[k] = res
        k += 1
        i = j + 1
    return ent_i[:k], ex_i[:k], side[:k], ret[:k], kind[:k]


def simulate(d, sig, tp=0.005, sl=0.05, slip=0.0002, max_hold=0):
    e, x, s, r, k = _sim(sig, d["c"], d["h"], d["l"], tp, sl, slip, max_hold)
    t = d["t"]
    return pd.DataFrame(dict(t_in=t[e], t_out=t[x], side=s, ret=r, kind=k, bars=x - e))


def portfolio(trades, max_concurrent=4):
    """تطبيق حد الصفقات المتزامنة على مستوى المحفظة (بترتيب زمني)."""
    if trades.empty:
        return trades
    trades = trades.sort_values("t_in").reset_index(drop=True)
    open_out = []; keep = np.zeros(len(trades), bool)
    for idx, (ti, to) in enumerate(zip(trades.t_in.to_numpy(), trades.t_out.to_numpy())):
        open_out = [x for x in open_out if x > ti]
        if len(open_out) < max_concurrent:
            keep[idx] = True; open_out.append(to)
    return trades[keep].reset_index(drop=True)


def summarize(tr, fee_rt, start_ms, end_ms):
    """fee_rt: إجمالي العمولة ذهاباً وإياباً (مثلاً 0.001 = 0.1%)."""
    tr = tr[(tr.t_in >= start_ms) & (tr.t_in < end_ms)]
    n = len(tr); days = (end_ms - start_ms) / 86_400_000
    if n == 0:
        return dict(n=0, per_day=0, wr=0, net=0, pf=0, days_with=0, maxgap=0, hold_h=0, longs=0)
    net = tr.ret.to_numpy() - fee_rt
    wins = (tr.kind == 1).sum()
    gp = net[net > 0].sum(); gl = -net[net < 0].sum()
    day = (tr.t_in // 86_400_000).to_numpy()
    all_days = np.arange(start_ms // 86_400_000, end_ms // 86_400_000)
    has = np.isin(all_days, day)
    gap = mx = 0
    for x in has:
        gap = 0 if x else gap + 1; mx = max(mx, gap)
    return dict(n=n, per_day=n / days, wr=wins / n * 100, net=net.sum() * 100,
                pf=gp / gl if gl > 0 else np.inf, days_with=has.mean() * 100, maxgap=mx,
                hold_h=tr.bars.mean() / 4, longs=int((tr.side == 1).sum()))
