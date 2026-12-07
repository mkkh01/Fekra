"""
الشبكة الموجهة: إشارات انعكاس + فلتر وضع السوق (تقلب عالٍ فقط).
الهدف: إيجاد تركيبة تتجاوز عقبة نسبة التعادل وتنجح خارج العينة.
"""
import sys, json, itertools
import numpy as np, pandas as pd
sys.path.insert(0, ".")
from app import config
from backtest_v3.common import load_tf, features, signals, FEE, SLIP

T0 = pd.Timestamp("2023-01-01").value//10**6
T1 = pd.Timestamp("2025-01-01").value//10**6
def gross(net): return (1+net)*((1+SLIP)*(1+FEE))/((1-SLIP)*(1-FEE)) - 1

def sim(f, mask, sl_pct, hold, tp_gross):
    o,h,l,c,t = f["o"],f["h"],f["l"],f["c"],f["t"]
    n=len(o); recs=[]; last=-10**9
    idx = np.where(mask)[0]
    for i in idx:
        if i+1>=n or i<300 or i<=last: continue
        e=i+1; ep=o[e]*(1+SLIP)*(1+FEE)
        tp = ep*(1+tp_gross) if tp_gross else None
        sl = ep*(1-sl_pct)
        end=min(e+hold,n); hit=None
        for j in range(e,end):
            if l[j]<=sl: hit=(j,"SL",sl); break
            if tp and h[j]>=tp: hit=(j,"TP",tp); break
        j,rs,px = hit if hit else (end-1,"TO",c[end-1])
        net=(px*(1-SLIP)*(1-FEE))/ep-1
        recs.append((t[e],net,rs)); last=j
    return recs

def st(recs):
    if len(recs)<30: return None
    a=np.array([r[1] for r in recs]); w=a[a>0]; ls=a[a<=0]; gl=-ls.sum()
    eq=pd.Series(1+a).cumprod().to_numpy(); dd=(eq/np.maximum.accumulate(eq)-1).min()
    days=max((recs[-1][0]-recs[0][0])/86400000,1)
    return dict(n=len(a), wr=len(w)/len(a)*100, net=float(a.sum()*100),
                pf=float(w.sum()/gl) if gl>1e-9 else 99., dd=float(dd*100),
                avg=float(a.mean()*100), tpd=len(a)/days,
                avgwin=float(w.mean()*100) if len(w) else 0)

if __name__=="__main__":
    FE={s:features(load_tf(s)) for s in config.V2_SYMBOLS[:12]}
    SIG={s:signals(f) for s,f in FE.items()}
    print("جاهز.")
    # مرشحات الوضع
    def mode_mask(f, kind):
        if kind=="all": return np.ones(f["n"],bool)
        if kind=="hi":  return np.nan_to_num(f["atr_rank"],nan=0.5) > 0.5
        if kind=="hi70":return np.nan_to_num(f["atr_rank"],nan=0.5) > 0.7
        if kind=="not_side_lo":
            return ~((f["adx"]<18) & (np.nan_to_num(f["atr_rank"],nan=0.5)<=0.5))
        return np.ones(f["n"],bool)
    combos=[]
    sigs=["capit15","capit20","rsi2_10","bb_lo","red3_bb","volclimax","mr_trend","capit15_hi"]
    for sname, mk, tpn, sl, hold in itertools.product(
            sigs, ("hi","hi70","not_side_lo"), (0.0025,0.005), (0.006,0.01,0.015,0.025), (8,16,32)):
        combos.append((sname,mk,tpn,sl,hold))
    print(f"{len(combos)} تركيبة")
    rows=[]
    for k,(sname,mk,tpn,sl,hold) in enumerate(combos):
        tr=[];va=[]
        for sym,f in FE.items():
            m = SIG[sym][sname] & mode_mask(f,mk)
            r = sim(f,m,sl,hold,gross(tpn))
            if not r: continue
            dr=pd.DataFrame(r,columns=["t","net","reason"])
            tr.append(dr[dr.t<T0]); va.append(dr[(dr.t>=T0)&(dr.t<T1)])
        if not tr or not va: continue
        a=st(pd.concat(tr).values.tolist()); b=st(pd.concat(va).values.tolist())
        if not(a and b): continue
        rows.append(dict(sig=sname,mode=mk,tp=tpn,sl=sl,hold=hold,a=a,b=b))
    rows.sort(key=lambda r:(r["a"]["pf"]+r["b"]["pf"])/2, reverse=True)
    print(f"\n{'sig':11s} {'mode':10s} {'TP':>5s} {'SL':>5s} {'hd':>3s} | "
          f"{'n':>5s} {'WR':>5s} {'PF':>5s} {'avgW':>6s} {'t/d':>5s} | {'n':>4s} {'WR':>5s} {'PF':>5s}")
    for r in rows[:28]:
        a,b=r["a"],r["b"]
        print(f"{r['sig']:11s} {r['mode']:10s} {r['tp']*100:4.2f}% {r['sl']*100:4.1f}% {r['hold']:3d} | "
              f"{a['n']:5d} {a['wr']:5.1f} {a['pf']:5.2f} {a['avgwin']:+5.2f}% {a['tpd']:5.2f} | "
              f"{b['n']:4d} {b['wr']:5.1f} {b['pf']:5.2f}")
    good=[r for r in rows if r["a"]["pf"]>=1.1 and r["b"]["pf"]>=1.05]
    print(f"\n>>> اجتازت (train PF>=1.10 & val PF>=1.05): {len(good)}")
    for r in good[:10]:
        a,b=r["a"],r["b"]
        print(f"  ✅ {r['sig']:11s} {r['mode']:10s} TP{r['tp']*100:.2f}% SL{r['sl']*100:.1f}% h{r['hold']} | "
              f"train n={a['n']} PF={a['pf']:.2f} WR={a['wr']:.1f}% | val n={b['n']} PF={b['pf']:.2f}")
    json.dump(rows[:80], open("backtest_v3/mode_out.json","w"), indent=1, default=float)
