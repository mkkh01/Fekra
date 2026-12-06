"""
دراسة حدثية: هل توجد ميزة إحصائية في أي إشارة على 15m؟
تقيس التوقع المستقبلي الصافي (بعد 0.24% تكاليف جولة) عند آفاق متعددة،
مع t-stat واحتساب الاستقرار السنوي. لا TP/SL هنا — نبحث عن الميزة أولاً.
"""
import sys, json
from pathlib import Path
import numpy as np, pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config

CACHE15 = Path("/home/user/.cache/klines15m")
COST = 0.0024  # 0.1% ضريبة ×2 + انزلاق 0.02%×2
HORIZONS = [4, 8, 16, 32, 96]

def load15(sym):
    d = np.load(CACHE15 / f"{sym}.npz")
    return d

def ema_np(x, n):
    a = 2/(n+1); out = np.empty_like(x); out[0] = x[0]
    for i in range(1, len(x)): out[i] = a*x[i] + (1-a)*out[i-1]
    return out

def rsi_np(x, n=14):
    d = np.diff(x, prepend=x[0]); up = np.maximum(d, 0); dn = np.maximum(-d, 0)
    a = 1/n; ru = np.empty_like(x); rd = np.empty_like(x); ru[0]=up[0]; rd[0]=dn[0]
    for i in range(1, len(x)):
        ru[i] = a*up[i] + (1-a)*ru[i-1]; rd[i] = a*dn[i] + (1-a)*rd[i-1]
    rs = ru/np.where(rd==0, np.nan, rd)
    return 100 - 100/(1+rs)

def rolling_std(x, n):
    c = pd.Series(x).rolling(n).std().to_numpy()
    return c

def build(sym):
    d = load15(sym)
    o,h,l,c,v,t = d["o"],d["h"],d["l"],d["c"],d["v"],d["t"]
    n = len(c)
    f = {}
    f["rsi2"] = rsi_np(c, 2)
    f["rsi14"] = rsi_np(c, 14)
    f["e20"] = ema_np(c, 20); f["e50"] = ema_np(c, 50); f["e200"] = ema_np(c, 200)
    ma20 = pd.Series(c).rolling(20).mean().to_numpy()
    sd20 = pd.Series(c).rolling(20).std().to_numpy()
    f["bb_lo"] = ma20 - 2*sd20; f["bb_up"] = ma20 + 2*sd20
    f["bbw"] = (4*sd20)/ma20
    f["vma"] = pd.Series(v).rolling(20).mean().to_numpy()
    f["ret1"] = np.r_[np.nan, np.diff(c)/c[:-1]]
    tr = np.maximum(h-l, np.maximum(np.abs(h-np.r_[np.nan,c[:-1]]), np.abs(l-np.r_[np.nan,c[:-1]])))
    f["atr"] = pd.Series(tr).ewm(alpha=1/14, adjust=False).mean().to_numpy()
    f["atrp"] = f["atr"]/c
    f["hour"] = ((t//3600000) % 24).astype(int)
    f["red"] = (c<o).astype(float)
    f["red3"] = pd.Series(f["red"]).rolling(3).sum().to_numpy()
    f["up"] = ((f["e50"]>f["e200"]) & (c>f["e200"])).astype(float)
    f["vwap24"] = (pd.Series(c*v).rolling(24*4).sum()/pd.Series(v).rolling(24*4).sum()).to_numpy()
    return dict(o=o,h=h,l=l,c=c,v=v,t=t,n=n,**f)

SIGNALS = {
 "rsi2<5":      lambda f: f["rsi2"] < 5,
 "rsi2<10":     lambda f: f["rsi2"] < 10,
 "rsi14<25":    lambda f: f["rsi14"] < 25,
 "rsi14<30":    lambda f: f["rsi14"] < 30,
 "bb_lo_close": lambda f: f["c"] < f["bb_lo"],
 "red3+bb":      lambda f: (f["red3"]>=3) & (f["c"]<f["bb_lo"]),
 "capit-2%":    lambda f: f["ret1"] < -0.02,
 "capit-1.5%":  lambda f: f["ret1"] < -0.015,
 "volclimax2x":  lambda f: (f["v"]>2*f["vma"]) & (f["c"]<f["o"]),
 "rsi2<10_up":  lambda f: (f["rsi2"]<10) & (f["up"]>0),
 "rsi14<30_up": lambda f: (f["rsi14"]<30) & (f["up"]>0),
 "vwap_dev-1.5%": lambda f: (f["c"] < f["vwap24"]*0.985),
 "squeeze_bo":  lambda f: (pd.Series(f["bbw"]).rolling(96).apply(lambda a: a[-1]<=np.nanpercentile(a,10), raw=True).to_numpy()==1) & (f["c"]>f["bb_up"]),
 "ema50_pull":  lambda f: (f["up"]>0) & (f["l"]<=f["e50"]) & (f["c"]>f["e50"]),
 "rsi2<10_uptime": lambda f: (f["rsi2"]<10) & (f["hour"].__lt__(12)),
}

def run():
    syms = config.SNIPER_SYMBOLS
    agg = {s: {h: [] for h in HORIZONS} for s in SIGNALS}
    counts = {s: 0 for s in SIGNALS}
    t0 = pd.Timestamp("2017-01-01")
    for k, sym in enumerate(syms):
        f = build(sym)
        n, c = f["n"], f["c"]
        for name, fn in SIGNALS.items():
            try:
                m = fn(f)
                m = np.asarray(m, dtype=bool)
            except Exception as e:
                print("skip", name, e); continue
            m[:250] = False; m[-100:] = False
            idx = np.where(m)[0]
            counts[name] += len(idx)
            for h in HORIZONS:
                ok = idx[idx+h < n]
                if len(ok)==0: continue
                fwd = c[ok+h]/c[ok] - 1 - COST
                agg[name][h].append(fwd)
        print(f"  {sym} done ({k+1}/{len(syms)})", flush=True)
    out = {}
    print("\n" + "="*100)
    print(f"{'signal':18s} {'n':>7s} | " + " | ".join(f"h={h:<3d} mean bps  t" for h in HORIZONS))
    print("="*100)
    for name in SIGNALS:
        row = {"n": counts[name]}
        line = f"{name:18s} {counts[name]:7d} | "
        for h in HORIZONS:
            if not agg[name][h]:
                line += f"{'':>18s}| "; continue
            a = np.concatenate(agg[name][h])
            mean = a.mean()*1e4
            se = a.std(ddof=1)/np.sqrt(len(a))*1e4
            t = mean/se if se>0 else 0
            row[f"h{h}"] = dict(mean_bps=float(mean), t=float(t), n=int(len(a)))
            line += f"{mean:+8.1f}bps t={t:5.1f} | "
        out[name] = row
        print(line)
    json.dump(out, open("/home/user/fekra/backtest_v2/event_out.json","w"), indent=1)

if __name__ == "__main__":
    run()
