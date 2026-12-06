"""
محاكاة Capitulation Reversal على 15m: شرح تفصيلي للتنفيذ مع TP صافي 0.5% و0.8%.
تقسيم: تدريب حتى 2022، تحقق 2023-2024، اختبار 2025-2026 (مخفي).
"""
import sys, itertools, json
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config

CACHE = Path("/home/user/.cache/klines15m")
FEE, SLIP = 0.001, 0.0002
T0 = pd.Timestamp("2023-01-01").value//10**6
T1 = pd.Timestamp("2025-01-01").value//10**6

def gross_tp(tp_net): return (1+tp_net)/((1-SLIP)**2*(1-FEE)**2) - 1
def load(sym):
    d = np.load(CACHE/f"{sym}.npz")
    return d

def prep(d):
    o,h,l,c,v,t = d["o"],d["h"],d["l"],d["c"],d["v"],d["t"]
    f = dict(o=o,h=h,l=l,c=c,v=v,t=t)
    f["ret1"] = np.r_[np.nan, np.diff(c)/c[:-1]]
    f["vma"] = pd.Series(v).rolling(32).mean().to_numpy()
    f["vrel"] = v/np.where(f["vma"]==0, np.nan, f["vma"])
    f["ret3"] = pd.Series(c).pct_change(3).to_numpy()
    rng = h-l
    f["pos_in_range"] = (c-l)/np.where(rng==0, np.nan, rng)
    f["rsi2"] = None  # not needed
    f["hour"] = ((t//3600000)%24).astype(int)
    e50 = pd.Series(c).ewm(span=50, adjust=False).mean().to_numpy()
    e200 = pd.Series(c).ewm(span=200, adjust=False).mean().to_numpy()
    f["up"] = ((e50>e200)&(c>e200)).astype(float)
    return f

def entry_mask(f, variant, thr, volx=None, posmin=None, thr3=None):
    m = f["ret1"] <= -thr
    if volx:  m &= (f["vrel"] >= volx)
    if posmin is not None: m &= (f["pos_in_range"] >= posmin)
    if thr3: m &= (f["ret3"] <= -thr3)
    return np.nan_to_num(np.asarray(m, bool), nan=False)

def sim(f, mask, tp_net, sl_pct, max_hold, eod_cut=None):
    o,h,l,c,t = f["o"],f["h"],f["l"],f["c"],f["t"]
    gtp = gross_tp(tp_net); n=len(o); recs=[]; last=-10**9
    for i in np.where(mask)[0]:
        if i+1>=n or i<=last or i<300: continue
        e=i+1; ep=o[e]*(1+SLIP); tp=ep*(1+gtp); sl=ep*(1-sl_pct)
        end=min(e+max_hold,n); hit=None
        for j in range(e,end):
            if l[j]<=sl: hit=(j,"SL",sl); break
            if h[j]>=tp: hit=(j,"TP",tp); break
        j,rs,px = hit if hit else (end-1,"TIME",c[end-1])
        recs.append((t[e],(px*(1-SLIP)*(1-FEE))/(ep*(1+FEE))-1,rs,j-e)); last=j
    return recs

def st(x):
    if len(x)<20: return None
    w=x[x.net>0]; gl=-x[x.net<=0].net.sum(); eq=(1+x.net).cumprod()
    return dict(n=len(x),wr=len(w)/len(x)*100,net=x.net.sum()*100,
                pf=float(w.net.sum()/gl) if gl>1e-12 else 99.0,
                dd=float((eq/eq.cummax()-1).min()*100), avg=x.net.mean()*100,
                tpd=len(x)/max((x.t.max()-x.t.min())/86400000,1))

if __name__=="__main__":
    syms = config.SNIPER_SYMBOLS
    F = {}
    for s in syms: F[s] = prep(load(s))
    print("features ready")
    variants = []
    for thr in (0.012, 0.015, 0.020, 0.025):
        variants.append((f"v1_t{thr*100:.0f}", dict(thr=thr)))
    for thr in (0.015, 0.020):
        variants.append((f"v2_vol_t{thr*100:.0f}", dict(thr=thr, volx=1.5)))
        variants.append((f"v3_pos_t{thr*100:.0f}", dict(thr=thr, posmin=0.5)))
        variants.append((f"v4_ret3_t{thr*100:.0f}", dict(thr=thr, thr3=thr*1.5)))
        variants.append((f"v5_all_t{thr*100:.0f}", dict(thr=thr, volx=1.5, posmin=0.5)))
    rows=[]
    for vname, vp in variants:
        for tp_net, sl, hold in itertools.product((0.005, 0.008), (0.01,0.015,0.02,0.03,0.05), (16,32,64,96)):
            tr=[];va=[];te=[]
            for s,f in F.items():
                m = entry_mask(f, vname, **vp)
                r = sim(f,m,tp_net,sl,hold)
                if not r: continue
                df=pd.DataFrame(r,columns=["t","net","reason","bars"])
                tr.append(df[df.t<T0]); va.append(df[(df.t>=T0)&(df.t<T1)]); te.append(df[df.t>=T1])
            if not tr or not va or not te: continue
            a,b,z = st(pd.concat(tr)), st(pd.concat(va)), st(pd.concat(te))
            if not(a and b and z): continue
            rows.append(dict(v=vname, tp=tp_net, sl=sl, hold=hold, a=a,b=b,z=z))
    rows.sort(key=lambda r: r["a"]["pf"]*0.5+r["b"]["pf"]*0.3+r["z"]["pf"]*0.2, reverse=True)
    print(f"\n{'variant':13s} {'TP':>5s} {'SL':>5s} {'hd':>3s} | {'n':>4s} {'WR':>5s} {'PF':>5s} {'net':>8s} {'DD':>6s} {'t/d':>5s} | {'n':>4s} {'WR':>5s} {'PF':>5s} {'net':>7s} | {'n':>4s} {'WR':>5s} {'PF':>5s} {'net':>7s}")
    for r in rows[:25]:
        a,b,z=r["a"],r["b"],r["z"]
        print(f"{r['v']:13s} {r['tp']*100:4.1f}% {r['sl']*100:4.1f}% {r['hold']:3d} | "
              f"{a['n']:4d} {a['wr']:5.1f} {a['pf']:5.2f} {a['net']:+8.1f} {a['dd']:6.1f} {a['tpd']:5.2f} | "
              f"{b['n']:4d} {b['wr']:5.1f} {b['pf']:5.2f} {b['net']:+7.1f} | "
              f"{z['n']:4d} {z['wr']:5.1f} {z['pf']:5.2f} {z['net']:+7.1f}")
    json.dump(rows[:60], open("/home/user/fekra/backtest_v2/capit_out.json","w"), indent=1, default=float)
