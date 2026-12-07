"""
التحسين النهائي على محرك v2: 
1) فلتر التقلب (استبعاد السوق العرضي منخفض التقلب — أثبت أنه خاسر)
2) إعادة معايرة على رأس مال 50$
الاختبار: تدريب / تحقق / مخفي — بمحرك الإنتاج الفعلي.
"""
import sys
import numpy as np, pandas as pd
sys.path.insert(0,".")
from app import config
from backtest_v3.common import load_tf, features, FEE, SLIP

T0=pd.Timestamp("2023-01-01").value//10**6
T1=pd.Timestamp("2025-01-01").value//10**6
COST=1-(1-SLIP)**2*(1-FEE)**2
def gross(net): return (1+net)*((1+SLIP)*(1+FEE))/((1-SLIP)*(1-FEE))-1

def sim(f, mask, sl, hold, frac=0.4, tp_net=0.008, be=True):
    o,h,l,c,t=f["o"],f["h"],f["l"],f["c"],f["t"]; n=len(o); recs=[]; last=-10**9
    TP=gross(tp_net); BEP=(1+SLIP)*(1+FEE)/((1-SLIP)*(1-FEE))-1
    for i in np.where(mask)[0]:
        if i+1>=n or i<300 or i<=last: continue
        e=i+1; ep=o[e]*(1+SLIP)*(1+FEE)
        tp=ep*(1+TP); slp=ep*(1-sl); bep=ep*(1+BEP)
        end=min(e+hold,n); j=e; done=False
        while j<end:
            if l[j]<=slp:
                recs.append((t[e],-sl-COST,"SL")); last=j; done=True; break
            if frac>0 and h[j]>=tp:
                leg1=frac*((tp*(1-SLIP)*(1-FEE))/ep-1)
                k=j+1; leg2=None; rs="TP+TIME"
                while k<end:
                    if be and l[k]<=bep:
                        leg2=(bep*(1-SLIP)*(1-FEE))/ep-1; rs="TP+BE"; break
                    k+=1
                if leg2 is None:
                    k=end-1; leg2=(c[k]*(1-SLIP)*(1-FEE))/ep-1
                recs.append((t[e],leg1+(1-frac)*leg2,rs)); last=k; done=True; break
            j+=1
        if done: continue
        k=end-1
        recs.append((t[e],(c[k]*(1-SLIP)*(1-FEE))/ep-1,"TIME")); last=k
    return recs

def st(r):
    if len(r)<20: return None
    a=np.array([x[1] for x in r]); w=a[a>0]; gl=-a[a<=0].sum()
    eq=pd.Series(1+a).cumprod().to_numpy()
    return dict(n=len(a),wr=len(w)/len(a)*100,
                pf=(w.sum()/gl) if gl>1e-9 else 99.,
                net=a.sum()*100, dd=(eq/np.maximum.accumulate(eq)-1).min()*100,
                avgwin=w.mean()*100 if len(w) else 0)

if __name__=="__main__":
    print("مقارنة: بلا فلتر تقلب vs مع فلتر (استبعاد عرضي-منخفض التقلب)\n")
    import gc
    def m_capit(f): return np.nan_to_num(f["ret1"],nan=0.0)<=-0.035
    def m_hi(f):    return np.nan_to_num(f["atr_rank"],nan=0.5)>0.5
    def m_notside(f):
        return ~((f["adx"]<18)&(np.nan_to_num(f["atr_rank"],nan=0.5)<=0.5))
    for tag, mfun in (("no_filter", lambda f: m_capit(f)),
                      ("vol>0.5", lambda f: m_capit(f)&m_hi(f)),
                      ("not_side_lo", lambda f: m_capit(f)&m_notside(f))):
        tr=[];va=[];te=[]
        for sym in config.V2_SYMBOLS[:16]:
            f=features(load_tf(sym))
            r=sim(f,mfun(f),0.12,48,0.4,0.008)
            del f; gc.collect()
            if not r: continue
            d=pd.DataFrame(r,columns=["t","net","reason"])
            tr.append(d[d.t<T0]); va.append(d[(d.t>=T0)&(d.t<T1)]); te.append(d[d.t>=T1])
        if not tr or not va or not te: continue
        a=st(pd.concat(tr).values.tolist()); b=st(pd.concat(va).values.tolist()); z=st(pd.concat(te).values.tolist())
        print(f"{tag:22s} | train PF={a['pf']:5.2f} n={a['n']:5d} | val PF={b['pf']:5.2f} n={b['n']:4d} | "
              f"TEST PF={z['pf']:5.2f} n={z['n']:4d} WR={z['wr']:5.1f}% صافي={z['net']:+7.1f}%")
