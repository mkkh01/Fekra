"""
مختبر البحث الكمي — CT Spot Engine v2
يقيس أول-لمسة (TP/SL) على شموع ساعية، مع عمولة 0.1% لكل جهة وانزلاق 0.02% لكل جهة.
لا تسرب مستقبلي: القرار على شمعة مغلقة، والتنفيذ على افتتاح الشمعة التالية.
"""
import sys, json
from pathlib import Path
import numpy as np, pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config

CACHE = Path("/home/user/.cache/klines1h")
FEE, SLIP = 0.001, 0.0002          # لكل جهة
COST_RT = 2 * (FEE + SLIP)          # 0.24%

# ─────────────────────── مؤشرات ───────────────────────
def load(sym):
    d = np.load(CACHE / f"{sym}.npz")
    return pd.DataFrame({k: d[k] for k in "tohlcv"})

def ema(s, n): return s.ewm(span=n, adjust=False).mean()
def rsi(s, n):
    d = s.diff(); up = d.clip(lower=0).ewm(alpha=1/n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1/n, adjust=False).mean()
    return 100 - 100/(1 + up/dn)
def atr(df, n=14):
    pc = df.c.shift(); tr = pd.concat([df.h-df.l, (df.h-pc).abs(), (df.l-pc).abs()], axis=1).max(axis=1)
    return tr.ewm(alpha=1/n, adjust=False).mean()
def adx(df, n=14):
    up = df.h.diff(); dn = -df.l.diff()
    plus = np.where((up > dn) & (up > 0), up, 0.0); minus = np.where((dn > up) & (dn > 0), dn, 0.0)
    tr = pd.concat([df.h-df.l, (df.h-df.c.shift()).abs(), (df.l-df.c.shift()).abs()], axis=1).max(axis=1)
    atr_ = tr.ewm(alpha=1/n, adjust=False).mean()
    pdi = 100*pd.Series(plus, index=df.index).ewm(alpha=1/n, adjust=False).mean()/atr_
    mdi = 100*pd.Series(minus, index=df.index).ewm(alpha=1/n, adjust=False).mean()/atr_
    dx = 100*(pdi-mdi).abs()/(pdi+mdi).replace(0, np.nan)
    return dx.ewm(alpha=1/n, adjust=False).mean()
def rolling_pct(s, n):  # رتبة مئوية للقيمة داخل نافذة
    return s.rolling(n).apply(lambda a: (a[-1] > a[:-1]).mean(), raw=True)

def prep(df):
    df = df.copy()
    df["e50"] = ema(df.c, 50); df["e200"] = ema(df.c, 200)
    df["e200d"] = ema(df.c, 200).shift(0)  # hourly
    # اتجاه يومي: EMA200 على إغلاقات يومية
    dt = pd.to_datetime(df.t, unit="ms")
    daily = df.assign(dt=dt).set_index("dt").resample("1D").agg({"c":"last","v":"sum"}).dropna()
    daily["d50"] = ema(daily.c, 50); daily["d200"] = ema(daily.c, 200)
    daily["d_trend"] = ((daily.d50 > daily.d200) & (daily.c > daily.d200)).astype(float)
    # إزاحة يوم واحد: اتجاه اليوم يُعرف فقط بعد إغلاق اليوم السابق (لا تسرب)
    dmap = daily.d_trend.shift(1).reindex(dt.dt.floor("D")).ffill().fillna(0).values
    df["dmap"] = dmap
    df["rsi"] = rsi(df.c, 14)
    df["atr"] = atr(df, 14); df["atrp"] = df.atr / df.c
    df["adx"] = adx(df, 14)
    df["vma"] = df.v.rolling(24).mean(); df["vrel"] = df.v / df.vma
    df["hh20"] = df.h.rolling(20).max().shift(1)
    df["ll20"] = df.l.rolling(20).min().shift(1)
    df["vol_rank"] = rolling_pct(df.atrp, 240)
    df["ret24"] = df.c.pct_change(24)
    return df, daily

# ─────────────────────── محاكاة أول-لمسة ───────────────────────
def simulate(df, sig_mask, side=1, tp_gross=0.01045, sl_gross=0.05, max_hold=168):
    """الدخول عند افتتاح الشمعة i+1 بعد إغلاق شمعة الإشارة i."""
    c = df.c.values; o = df.o.values; h = df.h.values; l = df.l.values; n = len(df)
    idxs = np.where(sig_mask)[0]
    trades = []
    last_exit = -1
    for i in idxs:
        if i <= 200 or i + 1 >= n or i <= last_exit:   # صفقة واحدة لكل عملة في الوقت نفسه
            continue
        e_i = i + 1
        entry = o[e_i] * (1 + SLIP) * (1 + FEE)
        tp_px = entry * (1 + tp_gross)
        sl_px = entry * (1 - sl_gross)
        end = min(e_i + max_hold, n)
        reason, ex_px, ex_i = "TIME", c[end-1], end-1
        for j in range(e_i, end):
            if l[j] <= sl_px:
                reason, ex_px, ex_i = "SL", sl_px, j; break
            if h[j] >= tp_px:
                reason, ex_px, ex_i = "TP", tp_px, j; break
        net = (ex_px * (1 - SLIP) * (1 - FEE)) / entry - 1
        trades.append(dict(i=e_i, t=df.t.values[e_i], exit_i=ex_i, reason=reason,
                           net=net, bars=ex_i-e_i+1))
        last_exit = ex_i
    return pd.DataFrame(trades)

def stats(tr):
    if len(tr) == 0:
        return dict(n=0)
    w = tr[tr.net > 0]; l = tr[tr.net <= 0]
    gp = w.net.sum(); gl = -l.net.sum()
    eq = (1 + tr.sort_values("t").net).cumprod()
    dd = (eq / eq.cummax() - 1).min()
    days = (tr.t.max() - tr.t.min()) / 86400000
    return dict(n=len(tr), wr=len(w)/len(tr)*100, net=tr.net.sum()*100,
                pf=(gp/gl) if gl > 0 else float("inf"),
                dd=dd*100, avg=tr.net.mean()*100, trades_pd=len(tr)/max(days,1),
                tp_rate=(tr.reason=="TP").mean()*100)

# ─────────────────────── عائلات الاستراتيجيات ───────────────────────
def strat_trend_pullback(df, rsi_max=35, atrp_max=0.012, adx_min=15, need_trend=1):
    return ((df.dmap >= need_trend) & (df.rsi < rsi_max) & (df.atrp <= atrp_max) &
            (df.adx >= adx_min) & (df.c > df.e200) & (df.c > df.o)).values

def strat_breakout(df, adx_min=20, vol_min=1.5):
    return ((df.dmap >= 1) & (df.c > df.hh20) & (df.vrel >= vol_min) &
            (df.adx >= adx_min)).values

def strat_momentum(df, adx_min=22, atrp_max=0.015):
    return ((df.dmap >= 1) & (df.e50 > df.e200) & (df.c > df.e50) &
            (df.adx >= adx_min) & (df.atrp <= atrp_max) & (df.ret24 > 0)).values

def strat_lowvol_uptrend(df, atrp_max=0.006, rsi_max=55):
    return ((df.dmap >= 1) & (df.atrp <= atrp_max) & (df.c > df.e200) &
            (df.rsi < rsi_max) & (df.ret24 > -0.01)).values

def strat_random(df, seed=7):
    rng = np.random.default_rng(seed)
    m = np.zeros(len(df), dtype=bool)
    m[rng.choice(np.arange(300, len(df)-200), size=max(1, len(df)//800), replace=False)] = True
    return m

if __name__ == "__main__":
    syms = config.SNIPER_SYMBOLS
    strategies = {
        "trend_pullback": strat_trend_pullback,
        "breakout": strat_breakout,
        "momentum": strat_momentum,
        "lowvol_uptrend": strat_lowvol_uptrend,
        "random": strat_random,
    }
    # تقسيم زمني صارم
    T0 = pd.Timestamp("2023-01-01").value//10**6
    T1 = pd.Timestamp("2025-01-01").value//10**6
    out = {}
    for name, fn in strategies.items():
        parts = {"train": [], "val": [], "test": []}
        for sym in syms[:16]:     # نصف العملات للبحث السريع
            df, _ = prep(load(sym))
            m = fn(df)
            tr = simulate(df, m)
            if len(tr) == 0: continue
            parts["train"].append(tr[tr.t < T0])
            parts["val"].append(tr[(tr.t >= T0) & (tr.t < T1)])
            parts["test"].append(tr[tr.t >= T1])
        out[name] = {k: stats(pd.concat(v)) for k, v in parts.items() if v}
        print(f"\n=== {name} ===")
        for k, s in out[name].items():
            print(f"  {k:5s} n={s.get('n',0):4d} WR={s.get('wr',0):5.1f}% "
                  f"net={s.get('net',0):+7.1f}% PF={s.get('pf',0):.2f} "
                  f"DD={s.get('dd',0):6.1f}% tr/d={s.get('trades_pd',0):.2f}")
    json.dump({k: {kk: {x: (None if isinstance(y, float) and np.isinf(y) else y)
                        for x, y in vv.items()} for kk, vv in v.items()}
               for k, v in out.items()}, open("/home/user/fekra/backtest_v2/research_out.json", "w"), indent=1)
