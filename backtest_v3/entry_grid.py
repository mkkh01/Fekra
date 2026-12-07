"""
الشبكة الكبرى: 17 إشارة × وقف × هدف × مدة — مع TP صافٍ 0.25% (التحدي الجديد).
تنفيذ واقعي: دخول عند افتتاح الشمعة التالية + انزلاق + عمولة.
تقسيم: 2017-2022 تدريب | 2023-2024 تحقق | 2025-2026 اختبار مخفي (لا يُستخدم في الفرز).
"""
import sys, json, itertools
import numpy as np, pandas as pd
sys.path.insert(0, ".")
from app import config
from backtest_v3.common import load_tf, features, signals, FEE, SLIP

T0 = pd.Timestamp("2023-01-01").value//10**6
T1 = pd.Timestamp("2025-01-01").value//10**6
def gross(net): return (1+net)*((1+SLIP)*(1+FEE))/((1-SLIP)*(1-FEE)) - 1
GTP = gross(0.0025)

def sim(f, mask, sl_pct, hold, tp_gross=GTP):
    o,h,l,c,t = f["o"],f["h"],f["l"],f["c"],f["t"]
    n=len(o); recs=[]; last=-10**9
    for i in np.where(mask)[0]:
        if i+1>=n or i<300 or i<=last: continue
        e=i+1; ep=o[e]*(1+SLIP)*(1+FEE)
        tp=ep*(1+tp_gross) if tp_gross else None
        sl=ep*(1-sl_pct)
        end=min(e+hold,n); hit=None
        for j in range(e,end):
            if l[j]<=sl: hit=(j,"SL",sl); break
            if tp and h[j]>=tp: hit=(j,"TP",tp); break
        j,rs,px = hit if hit else (end-1,"TO",c[end-1])
        net=(px*(1-SLIP)*(1-FEE))/ep-1
        recs.append((t[e],net,rs)); last=j
    return recs

def st(recs):
    if len(recs)<20: return None
    a=np.array([r[1] for r in recs])
    w=a[a>0]; ls=a[a<=0]; gl=-ls.sum()
    eq=pd.Series(1+a).cumprod().to_numpy(); dd=(eq/np.maximum.accumulate(eq)-1).min()
    days=max((recs[-1][0]-recs[0][0])/86400000,1)
    return dict(n=len(a), wr=len(w)/len(a)*100, net=a.sum()*100,
                pf=float(w.sum()/gl) if gl>1e-9 else 99.0,
                dd=float(dd*100), avg=float(a.mean()*100),
                tpd=len(a)/days,
                avgwin=float(w.mean()*100) if len(w) else 0,
                avgloss=float(ls.mean()*100) if len(ls) else 0)

if __name__=="__main__":
    print(f"TP صافي هدف: 0.25% | إجمالي مطلوب: {GTP*100:.3f}% | تكلفة الجولة: {2*(FEE+SLIP)*100:.2f}%")
    FE={}
    for s in config.V2_SYMBOLS:
        FE[s]=features(load_tf(s))
    print(f"ميزات {len(FE)} عملة جاهزة\n")
    SIGS={k:None for k in signals(FE[config.V2_SYMBOLS[0]])}
    rows=[]
    for sname in SIGS:
        for sl, hold in itertools.product((0.004,0.006,0.008,0.012,0.02,0.035),(4,8,16,32,64)):
            tr=[];va=[]
            for sym,f in FE.items():
                m = signals(f)[sname]
                r = sim(f,m,sl,hold)
                if not r: continue
                dr=pd.DataFrame(r,columns=["t","net","reason"])
                tr.append(dr[dr.t<T0]); va.append(dr[(dr.t>=T0)&(dr.t<T1)])
            if not tr or not va: continue
            a=st(pd.concat(tr).values.tolist()); b=st(pd.concat(va).values.tolist())
            if not(a and b): continue
            rows.append(dict(sig=sname, sl=sl, hold=hold, a=a, b=b))
    # الفرز: تدريب فقط (التحقق للمصادقة)
    rows.sort(key=lambda r: r["a"]["pf"], reverse=True)
    print(f"{len(rows)} تركيبة\n")
    print(f"{'signal':11s} {'SL':>5s} {'hd':>3s} | {'n':>5s} {'WR':>5s} {'PF':>5s} {'avgW':>6s} {'t/d':>4s} | {'n':>4s} {'WR':>5s} {'PF':>5s}")
    for r in rows[:30]:
        a,b=r["a"],r["b"]
        print(f"{r['sig']:11s} {r['sl']*100:4.2f}% {r['hold']:3d} | "
              f"{a['n']:5d} {a['wr']:5.1f} {a['pf']:5.2f} {a['avgwin']:+5.2f}% {a['tpd']:4.1f} | "
              f"{b['n']:4d} {b['wr']:5.1f} {b['pf']:5.2f}")
    good=[r for r in rows if r["a"]["pf"]>=1.05 and r["b"]["pf"]>=1.02]
    print(f"\n>>> تحقق معاً (train PF>=1.05 & val PF>=1.02): {len(good)}")
    for r in good[:12]:
        a,b=r["a"],r["b"]
        print(f"  {r['sig']:11s} SL {r['sl']*100:4.2f}% h{r['hold']:3d} | "
              f"train PF={a['pf']:.2f} n={a['n']} | val PF={b['pf']:.2f} n={b['n']}")
    json.dump([{**r} for r in rows[:120]], open("backtest_v3/entry_out.json","w"), indent=1, default=float)
