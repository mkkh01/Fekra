"""
النموذج المتماثل بالدولار: ربح $0.25 = خسارة $0.25 (1:1 صافياً).
الرياضيات: TP إجمالي = SL إجمالي + 0.48% (تعويض التكاليف المزدوجة 0.24%×2)
التعادل: فوز > 50% فقط. PF = WR/(1-WR).
"""
import sys, json, itertools
import numpy as np, pandas as pd
sys.path.insert(0, ".")
from app import config
from backtest_v3.common import load_tf, features, signals, FEE, SLIP

T0 = pd.Timestamp("2023-01-01").value//10**6
T1 = pd.Timestamp("2025-01-01").value//10**6
COST = 1 - (1-SLIP)**2*(1-FEE)**2   # 0.2398%

def sim_sym(f, mask, sl_gross, hold, extra_ratio=0.0):
    """TP إجمالي = SL + تكاليف الجولة (ليتساوى الدولار)."""
    tp_gross = sl_gross + COST + extra_ratio
    o,h,l,c,t = f["o"],f["h"],f["l"],f["c"],f["t"]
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
        net=(px*(1-SLIP)*(1-FEE))/ep-1
        recs.append((t[e],net,rs,j-e)); last=j
    return recs

def st(recs):
    if len(recs)<30: return None
    a=np.array([r[1] for r in recs]); w=a[a>0]; ls=a[a<=0]; gl=-ls.sum()
    eq=pd.Series(1+a).cumprod().to_numpy(); dd=(eq/np.maximum.accumulate(eq)-1).min()
    days=max((recs[-1][0]-recs[0][0])/86400000,1)
    return dict(n=len(a), wr=len(w)/len(a)*100, net=float(a.sum()*100),
                pf=float(w.sum()/gl) if gl>1e-9 else 99., dd=float(dd*100),
                tpd=len(a)/days, avg=float(a.mean()*100))

if __name__=="__main__":
    FE={s:features(load_tf(s)) for s in config.V2_SYMBOLS}
    SIG={s:signals(f) for s,f in FE.items()}
    print(f"نموذج متماثل: ربح دولار = خسارة دولار | التعادل عند فوز 50.0%\n")
    def mode_ok(f, mk):
        if mk=="all": return np.ones(f["n"],bool)
        r = np.nan_to_num(f["atr_rank"],nan=0.5)
        if mk=="hi": return r>0.5
        if mk=="hi70": return r>0.7
        if mk=="lo": return r<=0.5
        return np.ones(f["n"],bool)
    sigs=["capit15","capit20","capit25","rsi2_5","rsi2_10","rsi14_25","bb_lo",
          "red3_bb","volclimax","mr_trend","mr_range","squeeze_bo"]
    rows=[]
    for sname,mk,sl,hold in itertools.product(sigs,("all","hi","hi70"),(0.006,0.008,0.010,0.015,0.020),(8,16,32,64)):
        tr=[];va=[]
        for sym,f in FE.items():
            m = SIG[sym][sname] & mode_ok(f,mk)
            r = sim_sym(f,m,sl,hold)
            if not r: continue
            dr=pd.DataFrame(r,columns=["t","net","reason","bars"])
            tr.append(dr[dr.t<T0]); va.append(dr[(dr.t>=T0)&(dr.t<T1)])
        if not tr or not va: continue
        a=st(pd.concat(tr).values.tolist()); b=st(pd.concat(va).values.tolist())
        if not(a and b): continue
        rows.append(dict(sig=sname,mode=mk,sl=sl,hold=hold,a=a,b=b))
    rows.sort(key=lambda r:min(r["a"]["pf"],r["b"]["pf"]), reverse=True)
    print(f"{len(rows)} تركيبة | عرض أفضل 25 حسب أسوأ PF (تدريب/تحقق):\n")
    print(f"{'sig':11s} {'mode':5s} {'SL=TP*':>7s} {'hd':>3s} | {'n':>5s} {'WR':>5s} {'PF':>5s} {'t/d':>5s} | {'n':>5s} {'WR':>5s} {'PF':>5s}")
    for r in rows[:25]:
        a,b=r["a"],r["b"]
        print(f"{r['sig']:11s} {r['mode']:5s} {r['sl']*100:5.2f}% {r['hold']:3d} | "
              f"{a['n']:5d} {a['wr']:5.1f} {a['pf']:5.2f} {a['tpd']:5.1f} | "
              f"{b['n']:5d} {b['wr']:5.1f} {b['pf']:5.2f}")
    good=[r for r in rows if r["a"]["pf"]>=1.10 and r["b"]["pf"]>=1.10]
    print(f"\n>>> اجتازت WR>52% في الفترتين (PF>=1.10): {len(good)}")
    for r in good[:15]:
        a,b=r["a"],r["b"]
        print(f"  ✅ {r['sig']:11s} {r['mode']:5s} SL/TP {r['sl']*100:.2f}%/+{(r['sl']+COST)*100:.2f}% h{r['hold']:2d} | "
              f"train WR={a['wr']:.1f}% PF={a['pf']:.2f} n={a['n']} | val WR={b['wr']:.1f}% PF={b['pf']:.2f}")
    json.dump(rows[:100], open("backtest_v3/sym_out.json","w"), indent=1, default=float)
