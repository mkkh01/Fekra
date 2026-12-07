"""
هل يمكن تصميم يلبي قيد المستخدم بدقة؟
  خسارة قصوى $0.25 على $50  →  حجم المركز P <= 0.25/(SL×1.002)
  ربح لكل صفقة رابحة >= $0.25 →  P × avgWin% >= 0.25
نجرب تصميم الكابيتيوليشن مع وقف ضيق + خروج زمني، ونفحص كل فترة.
"""
import sys, itertools
import numpy as np, pandas as pd
sys.path.insert(0,".")
from app import config
from backtest_v3.common import load_tf, features, FEE, SLIP

T0=pd.Timestamp("2023-01-01").value//10**6
T1=pd.Timestamp("2025-01-01").value//10**6
COST=1-(1-SLIP)**2*(1-FEE)**2
def gross(net): return (1+net)*((1+SLIP)*(1+FEE))/((1-SLIP)*(1-FEE))-1
TP1=gross(0.008); BEP=(1+SLIP)*(1+FEE)/((1-SLIP)*(1-FEE))-1  # سعر التعادل

def sim(f, mask, sl, hold, frac):
    o,h,l,c,t=f["o"],f["h"],f["l"],f["c"],f["t"]; n=len(o); recs=[]; last=-10**9
    for i in np.where(mask)[0]:
        if i+1>=n or i<300 or i<=last: continue
        e=i+1; ep=o[e]*(1+SLIP)*(1+FEE)
        tp=ep*(1+TP1); slp=ep*(1-sl); bep=ep*(1+BEP)
        end=min(e+hold,n); j=e; done=False
        while j<end:                      # المرحلة 1
            if l[j]<=slp:
                recs.append((t[e], -sl-COST+sl*0, "SL")); last=j; done=True; break
            if frac>0 and h[j]>=tp:
                leg1=frac*((tp*(1-SLIP)*(1-FEE))/ep-1)
                k=j+1; leg2=None; rs="TP+TIME"
                while k<end:
                    if l[k]<=bep: leg2=(bep*(1-SLIP)*(1-FEE))/ep-1; rs="TP+BE"; break
                    k+=1
                if leg2 is None:
                    k=end-1; leg2=(c[k]*(1-SLIP)*(1-FEE))/ep-1
                recs.append((t[e], leg1+(1-frac)*leg2, rs)); last=k; done=True; break
            j+=1
        if done: continue
        k=end-1
        recs.append((t[e],(c[k]*(1-SLIP)*(1-FEE))/ep-1,"TIME")); last=k
    return recs

def st(r):
    if len(r)<20: return None
    a=np.array([x[1] for x in r]); w=a[a>0]
    gl=-a[a<=0].sum()
    return dict(n=len(a),wr=len(w)/len(a)*100,pf=(w.sum()/gl) if gl>1e-9 else 99.,
                avgwin=w.mean()*100 if len(w) else 0, avg=a.mean()*100)

if __name__=="__main__":
    print("تصميم الكابيتيوليشن مع وقف ضيق — هل يحقق القيد الاقتصادي؟\n")
    print(f"{'SL':>5s} {'hold':>4s} {'frac':>4s} | {'TEST n':>6s} {'WR':>5s} {'PF':>5s} {'avgWin%':>8s} | "
          f"{'Pmax($)':>8s} {'ربح متوقع':>9s} {'يحقق؟':>6s}")
    FE={s:features(load_tf(s)) for s in config.V2_SYMBOLS[:16]}
    for sl,hold,frac in itertools.product((0.012,0.015,0.02),(32,48,64),(0.4,0.0,0.6,1.0)):
        te=[]
        for sym,f in FE.items():
            m=np.nan_to_num(f["ret1"],nan=0.0)<=-0.035
            r=sim(f,m,sl,hold,frac)
            if not r: continue
            d=pd.DataFrame(r,columns=["t","net","reason"]); te.append(d[d.t>=T1])
        if not te: continue
        x=pd.concat(te); s=st(x.values.tolist())
        if not s: continue
        Pmax=0.25/(sl*1.002)                        # حجم المركز الأقصى بالدولار
        win_usd=Pmax*s['avgwin']/100                # ربح متوسط بأقصى مركز
        ok = "✅" if (s['pf']>1.15 and win_usd>=0.25) else "❌"
        print(f"{sl*100:4.1f}% {hold:4d} {frac:4.2f} | {s['n']:6d} {s['wr']:5.1f} {s['pf']:5.2f} {s['avgwin']:7.2f}% | "
              f"{Pmax:8.2f} {win_usd:8.2f}$ {ok:>6s}")
