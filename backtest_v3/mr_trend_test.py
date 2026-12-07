"""اختبار mr_trend بحواجز أكبر + التحقق خارج العينة."""
import sys
import numpy as np, pandas as pd
sys.path.insert(0,".")
from app import config
from backtest_v3.common import load_tf, features, signals, FEE, SLIP

T0 = pd.Timestamp("2023-01-01").value//10**6
T1 = pd.Timestamp("2025-01-01").value//10**6
COST = 1-(1-SLIP)**2*(1-FEE)**2

def sim(f, mask, sl_gross, hold, tp_mult=1.0):
    tp_gross = sl_gross*tp_mult + COST
    o,h,l,c,t=f["o"],f["h"],f["l"],f["c"],f["t"]
    n=len(o); recs=[]; last=-10**9
    for i in np.where(mask)[0]:
        if i+1>=n or i<300 or i<=last: continue
        e=i+1; ep=o[e]*(1+SLIP)*(1+FEE)
        tp=ep*(1+tp_gross); sl=ep*(1-sl_gross)
        end=min(e+hold,n); hit=None
        for j in range(e,end):
            if l[j]<=sl: hit=(j,"SL",sl); break
            if h[j]>=tp: hit=(j,"TP",tp); break
        j,rs,px = hit if hit else (end-1,"TO",c[end-1])
        recs.append((t[e],(px*(1-SLIP)*(1-FEE))/ep-1,rs)); last=j
    return recs

def st(r):
    if len(r)<20: return None
    a=np.array([x[1] for x in r]); w=a[a>0]; gl=-a[a<=0].sum()
    eq=pd.Series(1+a).cumprod().to_numpy()
    return dict(n=len(a),wr=len(w)/len(a)*100,net=a.sum()*100,
                pf=w.sum()/gl if gl>1e-9 else 99.,
                dd=(eq/np.maximum.accumulate(eq)-1).min()*100)

if __name__=="__main__":
    print("mr_trend = RSI14<32 & ADX>=18 & close>EMA200(15m) — تصحيح في اتجاه صاعد\n")
    print(f"{'SL':>6s} {'TP*':>6s} {'hold':>4s} | {'TRAIN n':>7s} {'WR':>5s} {'PF':>5s} | {'VAL n':>5s} {'WR':>5s} {'PF':>5s} | {'TEST n':>5s} {'WR':>5s} {'PF':>5s} {'net':>7s} {'t/d':>5s}")
    for sl in (0.02,0.03,0.04,0.05,0.07):
        for hold in (48,96,192):
            tr=[];va=[];te=[]
            for sym in config.V2_SYMBOLS:
                f=features(load_tf(sym)); m=signals(f)["mr_trend"]
                r=sim(f,m,sl,hold)
                if not r: continue
                d=pd.DataFrame(r,columns=["t","net","reason"])
                tr.append(d[d.t<T0]); va.append(d[(d.t>=T0)&(d.t<T1)]); te.append(d[d.t>=T1])
            if not tr or not va or not te: continue
            a=st(pd.concat(tr).values.tolist()); b=st(pd.concat(va).values.tolist()); z=pd.concat(te)
            zs=st(z.values.tolist())
            if not(a and b and zs): continue
            days=(z.t.max()-z.t.min())/86400000
            print(f"{sl*100:5.1f}% {(sl+COST)*100:5.2f}% {hold:4d} | {a['n']:7d} {a['wr']:5.1f} {a['pf']:5.2f} | "
                  f"{b['n']:5d} {b['wr']:5.1f} {b['pf']:5.2f} | {zs['n']:5d} {zs['wr']:5.1f} {zs['pf']:5.2f} "
                  f"{zs['net']:+7.1f} {z.nunique if False else len(z)/days:5.2f}")
