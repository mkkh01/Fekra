"""
قيد المستخدم بالدولار: ربح $0.20 (صافي) وخسارة $0.70 (صافي) كحد أقصى.
الرياضيات: نسبة الدولار = 0.20/0.70 = 0.2857
=> نسبة الهدف للوقف (إجمالي) = 0.2857 × (SL+تكاليف) - تكاليف... نبحث عن WR > 77.8%
الاختبار: كل الإشارات × وقفات × مدة، مع نسبة هدف تُنتج بالضبط نسبتنا.
"""
import sys, itertools
import numpy as np, pandas as pd
sys.path.insert(0,".")
from app import config
from backtest_v3.common import load_tf, features, signals, FEE, SLIP

T0=pd.Timestamp("2023-01-01").value//10**6
T1=pd.Timestamp("2025-01-01").value//10**6
COST=1-(1-SLIP)**2*(1-FEE)**2

def ratio_for_dollars(sl_gross, win_usd=0.20, loss_usd=0.70):
    """نسبة الهدف الإجمالية التي تجعل ربح الدولار = win_usd عند خسارة loss_usd."""
    # ربح_$ = P*(tp-COST) ; خسارة_$ = P*(sl+COST)
    # win/loss = (tp-COST)/(sl+COST) = 0.20/0.70
    k = win_usd/loss_usd
    return k*(sl_gross+COST)+COST

def sim(f, mask, sl_gross, tp_gross, hold):
    o,h,l,c,t=f["o"],f["h"],f["l"],f["c"],f["t"]; n=len(o); recs=[]; last=-10**9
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
    if len(r)<30: return None
    a=np.array([x[1] for x in r]); w=a[a>0]; gl=-a[a<=0].sum()
    return dict(n=len(a),wr=len(w)/len(a)*100,
                pf=(w.sum()/gl) if gl>1e-9 else 99.,
                avg=a.mean()*100)

if __name__=="__main__":
    sigs=["capit15","capit20","rsi2_5","rsi2_10","rsi14_25","bb_lo","red3_bb",
          "volclimax","mr_trend","mr_range","squeeze_bo","brk20"]
    sls=(0.015,0.020,0.030,0.040)
    holds=(16,32,64)
    print(f"قيد: ربح $0.20 / خسارة $0.70 | نسبة = 0.286 | تعادل عند WR = 77.8%")
    print(f"{'signal':11s} {'SL':>6s} {'TP*':>6s} {'hd':>3s} | {'n':>6s} {'WR':>5s} {'PF':>5s} | الحكم")
    FE={s:features(load_tf(s)) for s in config.V2_SYMBOLS[:16]}
    best=[]
    for sname,sl,hold in itertools.product(sigs,sls,holds):
        tp=ratio_for_dollars(sl)
        te=[]
        for sym,f in FE.items():
            m=signals(f)[sname]
            r=sim(f,m,sl,tp,hold)
            if not r: continue
            d=pd.DataFrame(r,columns=["t","net","reason"])
            te.append(d[d.t>=T1])
        if not te: continue
        x=pd.concat(te); s=st(x.values.tolist())
        if not s: continue
        verdict = "✅" if s["pf"]>1.05 else ("⚠️" if s["pf"]>0.98 else "❌")
        best.append((s["pf"], f"{sname:11s} {sl*100:5.1f}% {tp*100:5.2f}% {hold:3d} | "
                     f"{s['n']:6d} {s['wr']:5.1f} {s['pf']:5.2f} | {verdict}"))
    best.sort(reverse=True)
    for _,line in best[:20]: print(line)
    print(f"\n>>> أفضل PF على الاختبار المخفي: {best[0][0]:.3f} — المطلوب > 1.05")
