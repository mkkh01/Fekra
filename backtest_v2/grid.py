"""
بحث شبكي صارم: TP ثابت لصافي +0.8% بعد العمولة والانزلاق، وSL متغير.
التدريب 2017-2022 فقط. التحقق 2023-2024. الاختبار 2025-2026 مخفي حتى النهاية.
"""
import sys, itertools, json
from pathlib import Path
import numpy as np, pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config
from backtest_v2.research import load, prep, ema, rsi, atr, adx

FEE, SLIP = 0.001, 0.0002
TP_NET = 0.008
# سعر الهدف بحيث يكون الصافي 0.8% بالضبط بعد كل التكاليف
GROSS_TP = (1+TP_NET)/((1-SLIP)**2*(1-FEE)**2) - 1

T0 = pd.Timestamp("2023-01-01").value//10**6
T1 = pd.Timestamp("2025-01-01").value//10**6

def simulate_vec(o, h, l, c, t, idxs, gross_tp, sl_pct, max_hold):
    """محاكاة أول-لمسة. الدخول عند افتتاح الشمعة التالية للإشارة."""
    n = len(o); recs = [] ; last_exit = -10**9
    for i in idxs:
        if i + 1 >= n or i <= last_exit: continue
        e = i + 1
        entry_px = o[e]*(1+SLIP)
        tp_px = entry_px*(1+gross_tp)
        sl_px = entry_px*(1-sl_pct)
        end = min(e+max_hold, n); hit=None
        for j in range(e, end):
            if l[j] <= sl_px: hit=(j,"SL",sl_px); break
            if h[j] >= tp_px: hit=(j,"TP",tp_px); break
        if hit is None: j, reason, px = end-1, "TIME", c[end-1]
        else: j, reason, px = hit
        net = (px*(1-SLIP)*(1-FEE))/(entry_px*(1+FEE)) - 1
        recs.append((t[e], net, reason, j-e))
        last_exit = j
    return recs

def run_one(sym, feats, entry_name, params, sl_pct, max_hold):
    o,h,l,c,t = feats["o"],feats["h"],feats["l"],feats["c"],feats["t"]
    m = entry_mask(feats, entry_name, params)
    recs = simulate_vec(o,h,l,c,t, np.where(m)[0], GROSS_TP, sl_pct, max_hold)
    return recs

def entry_mask(f, name, p):
    base = np.zeros(len(f["c"]), bool)
    if name == "rsi_trend":       # ارتداد RSI داخل اتجاه
        return (f["dmap"]>0)&(f["rsi"]<p["rsi"])&(f["c"]>f["e200"])
    if name == "rsi_flat":        # ارتداد RSI دون فلتر اتجاه
        return (f["rsi"]<p["rsi"])&(f["c"]>f["e50"]*0)  # placeholder
    if name == "bb_lower":
        return (f["dmap"]>0)&(f["c"]<f["bb_lo"])&(f["rsi"]<p["rsi"])
    if name == "vol_climax":      # ذروة بيع بحجم مرتفع وشمعة انعكاس
        return (f["dmap"]>0)&(f["vrel"]>p["vol"])&(f["rsi"]<p["rsi"])&(f["c"]>f["o"])
    if name == "ema_pull":
        return (f["dmap"]>0)&(f["e50"]>f["e200"])&(f["l"]<=f["e50"]*1.002)&(f["c"]>f["e50"])&(f["rsi"]<p["rsi"])
    if name == "breakout":
        return (f["dmap"]>0)&(f["c"]>f["hh20"])&(f["vrel"]>p["vol"])&(f["adx"]>p["adx"])
    if name == "down_rsi":        # شراء قيعان دون فلتر اتجاهي (Mean reversion خالص)
        return (f["rsi"]<p["rsi"])&(f["c"]<f["e200"])
    if name == "range_rev":       # في سوق عرضي: RSI منخفض و ADX منخفض
        return (f["rsi"]<p["rsi"])&(f["adx"]<p["adx"])&(f["c"]>f["bb_lo"])
    return base

def add_features(df):
    f = dict(o=df.o.values,h=df.h.values,l=df.l.values,c=df.c.values,t=df.t.values)
    f["e50"]=df.e50.values; f["e200"]=df.e200.values; f["rsi"]=df.rsi.values
    f["adx"]=df.adx.values; f["vrel"]=df.vrel.values; f["hh20"]=df.hh20.values
    f["dmap"]=df.dmap.values
    mid = df.c.rolling(20).mean(); sd = df.c.rolling(20).std()
    f["bb_lo"] = (mid - 2.0*sd).values
    return f

def summarize(recs):
    if not recs: return dict(n=0)
    r = pd.DataFrame(recs, columns=["t","net","reason","bars"])
    w = r[r.net>0]; ls = r[r.net<=0]
    gl = -ls.net.sum()
    eq=(1+r.net).cumprod(); dd=(eq/eq.cummax()-1).min()
    return dict(n=len(r), wr=len(w)/len(r)*100, net=r.net.sum()*100,
                pf=(w.net.sum()/gl) if gl>1e-12 else 999,
                dd=dd*100, avg=r.net.mean()*100,
                exp=r.net.mean()*100)

if __name__ == "__main__":
    syms = config.SNIPER_SYMBOLS
    print(f"TP صافي {TP_NET*100:.1f}% -> إجمالي {GROSS_TP*100:.3f}% | تكاليف الجولة {2*(FEE+SLIP)*100:.2f}%")
    FEATS = {}
    for s in syms:
        df,_ = prep(load(s)); FEATS[s] = add_features(df)
    print("features ready")

    grid = []
    entries = {
        "rsi_trend": [dict(rsi=r) for r in (20,25,30,35)],
        "down_rsi":  [dict(rsi=r) for r in (15,20,25,30)],
        "range_rev": [dict(rsi=r, adx=a) for r in (20,25,30) for a in (15,20,25)],
        "vol_climax":[dict(rsi=r, vol=v) for r in (25,30,35) for v in (1.5,2.0)],
        "ema_pull":  [dict(rsi=r) for r in (40,50,60)],
        "breakout":  [dict(vol=v, adx=a) for v in (1.5,2.0) for a in (20,25)],
        "bb_lower":  [dict(rsi=r) for r in (25,30,35)],
    }
    sls = (0.008, 0.012, 0.020, 0.030)
    holds = (48, 168, 336)

    results = []
    for ename, plist in entries.items():
        for p, sl, hold in itertools.product(plist, sls, holds):
            tr=[]; va=[]
            for s in syms:
                f = FEATS[s]
                recs = run_one(s, f, ename, p, sl, hold)
                if not recs: continue
                r = pd.DataFrame(recs, columns=["t","net","reason","bars"])
                tr.append(r[r.t<T0]); va.append(r[(r.t>=T0)&(r.t<T1)])
            tr = pd.concat(tr) if tr else pd.DataFrame(columns=["t","net","reason","bars"])
            va = pd.concat(va) if va else pd.DataFrame(columns=["t","net","reason","bars"])
            st_tr = summarize(tr.values.tolist()); st_va = summarize(va.values.tolist())
            if st_tr.get("n",0) < 150: continue
            results.append(dict(entry=ename, params=p, sl=sl, hold=hold,
                                train=st_tr, val=st_va))
    results.sort(key=lambda r: r["train"]["pf"], reverse=True)
    print(f"\n{len(results)} combos | أفضل 15 حسب معامل الربح (تدريب 2017-2022):\n")
    print(f"{'entry':12s} {'params':28s} {'SL':>5s} {'hold':>4s} | "
          f"{'n':>4s} {'WR':>5s} {'net':>8s} {'PF':>5s} {'DD':>6s} | {'n':>4s} {'WR':>5s} {'PF':>5s} {'net':>8s}")
    for r in results[:15]:
        a,b = r["train"], r["val"]
        print(f"{r['entry']:12s} {str(r['params']):28s} {r['sl']*100:4.1f}% {r['hold']:4d} | "
              f"{a['n']:4d} {a['wr']:5.1f} {a['net']:+8.1f} {a['pf']:5.2f} {a['dd']:6.1f} | "
              f"{b.get('n',0):4d} {b.get('wr',0):5.1f} {b.get('pf',0):5.2f} {b.get('net',0):+8.1f}")
    json.dump([{**r, "params": r["params"]} for r in results[:60]],
              open("/home/user/fekra/backtest_v2/grid_out.json","w"), indent=1, default=float)
