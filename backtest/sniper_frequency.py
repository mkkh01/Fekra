"""
تحليل تكرار إشارات SNIPER: يطبّق نفس منطق app.strategy.sniper_scan_debug (نسخة متجهة)
على بيانات الكاش (12000 شمعة/عملة) ويحاكي TP 0.75% / SL 5% من سعر إغلاق شمعة الإشارة.
الهدف: معرفة كم صفقة متوقعة يومياً، وكيف تتوزع زمنياً، وأثر فلتر EMA200.
"""
import sys, os
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config, strategy as st

CACHE = "/home/user/cache_backtest"

def signals(df, p, trend=True, vol_mult=None, rsi_ov=None, bb=None):
    c, o, h, l, v = (df[k].to_numpy() for k in ("close", "open", "high", "low", "volume"))
    s = pd.Series(c)
    bb = bb or p["bb_std"]
    sma, sd = s.rolling(20).mean().to_numpy(), s.rolling(20).std().to_numpy()
    lo, up = sma - bb * sd, sma + bb * sd
    r = st.rsi(s, p["rsi_period"]).to_numpy()
    e = st.ema(s, p["ema_span"]).to_numpy()
    vm = vol_mult or p["vol_mult"]
    vok = v >= vm * pd.Series(v).rolling(20).mean().to_numpy()
    ov = rsi_ov or p["rsi_oversold"]; ob = 100 - ov
    lt = (c >= e * 0.99) if trend else np.ones_like(c, bool)
    stt = (c <= e * 1.01) if trend else np.ones_like(c, bool)
    L = (l < lo) & (r < ov) & lt & (c > o) & vok
    S = (h > up) & (r > ob) & stt & (c < o) & vok
    sig = np.where(L, 1, np.where(S, -1, 0)); sig[:220] = 0
    return sig

def simulate(df, sig, tp=0.0075, sl=0.05, fee=0.0004):
    c, h, l = df["close"].to_numpy(), df["high"].to_numpy(), df["low"].to_numpy()
    t = df["open_time"]; out = []; i = 0; n = len(df)
    while i < n - 1:
        sd = sig[i]
        if sd == 0: i += 1; continue
        px = c[i]; tpp = px * (1 + sd * tp); slp = px * (1 - sd * sl); res = None
        for j in range(i + 1, n):
            if sd == 1:
                if l[j] <= slp: res = ("L", -sl - fee); break
                if h[j] >= tpp: res = ("W", tp - fee); break
            else:
                if h[j] >= slp: res = ("L", -sl - fee); break
                if l[j] <= tpp: res = ("W", tp - fee); break
        if res is None: break
        out.append((t.iloc[i], sd, res[0], res[1], j - i)); i = j + 1
    return out

def run(label, **kw):
    p = config.SNIPER; rows = []
    for s in config.SNIPER_SYMBOLS:
        f = f"{CACHE}/{s}_15m_12000.pkl"
        if not os.path.exists(f): continue
        df = pd.read_pickle(f)
        for r in simulate(df, signals(df, p, **kw)): rows.append((s,) + r)
    d = pd.DataFrame(rows, columns=["sym", "t", "side", "res", "pnl", "bars"])
    w = (d.res == "W").sum(); n = len(d)
    days = 12000 / 96
    print(f"{label:38s} trades={n:4d}  WR={w / max(n,1) * 100:5.1f}%  per-day={n / days:4.2f}  "
          f"net={d.pnl.sum() * 100:+6.1f}%  longs={int((d.side==1).sum())} shorts={int((d.side==-1).sum())}")
    return d

if __name__ == "__main__":
    base = run("CURRENT (live params)")
    base["day"] = pd.to_datetime(base.t).dt.date
    g = base.groupby("day").size()
    alld = pd.date_range(pd.read_pickle(f"{CACHE}/BTCUSDT_15m_12000.pkl").open_time.iloc[0].date(),
                         "2026-10-12", freq="D").date
    g = g.reindex(alld, fill_value=0)
    print(f"\n  days with 0 trades: {(g == 0).sum()} / {len(g)}  | longest gap: ", end="")
    gap = mx = 0
    for x in g.values:
        gap = gap + 1 if x == 0 else 0; mx = max(mx, gap)
    print(f"{mx} days | busiest day: {g.max()} trades ({g.idxmax()})")
    print("  trades per week:", list(g.groupby(np.arange(len(g)) // 7).sum().values))
    print()
    run("no EMA200 trend filter", trend=False)
    run("vol 1.0x", vol_mult=1.0)
    run("RSI 20/80", rsi_ov=20.0)
    run("BB 2.6", bb=2.6)
    run("BB 2.6 + RSI 20/80", bb=2.6, rsi_ov=20.0)
