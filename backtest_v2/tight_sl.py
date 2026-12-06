"""حدود الجدوى: TP صافي 0.8% مع SL ضيق — أين تنهار الرياضيات؟"""
import sys, itertools
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config
from backtest_v2.research import load, ema, rsi, atr, adx
from backtest_v2.daily_scan import resample, feats

FEE, SLIP = 0.001, 0.0002
TP_NET = 0.008
GROSS = (1+TP_NET)/((1-SLIP)**2*(1-FEE)**2) - 1
T0 = pd.Timestamp("2023-01-01").value//10**6
T1 = pd.Timestamp("2025-01-01").value//10**6

def sim(f, mask, sl_pct, max_hold):
    o,h,l,c,t=f["o"],f["h"],f["l"],f["c"],f["t"]; n=len(o); recs=[]; last=-10**9
    for i in np.where(mask)[0]:
        if i+1>=n or i<=last or i<60: continue
        e=i+1; ep=o[e]*(1+SLIP); tp=ep*(1+GROSS); sl=ep*(1-sl_pct)
        end=min(e+max_hold,n); hit=None
        for j in range(e,end):
            if l[j]<=sl: hit=(j,"SL",sl); break
            if h[j]>=tp: hit=(j,"TP",tp); break
        j,rs,px = hit if hit else (end-1,"TIME",c[end-1])
        recs.append((t[e],(px*(1-SLIP)*(1-FEE))/(ep*(1+FEE))-1,rs)); last=j
    return recs

def st(x):
    if len(x)<30: return None
    w=x[x.net>0]; gl=-x[x.net<=0].net.sum()
    eq=(1+x.net).cumprod()
    return dict(n=len(x),wr=len(w)/len(x)*100,net=x.net.sum()*100,
                pf=(w.net.sum()/gl) if gl>1e-12 else 99,
                dd=(eq/eq.cummax()-1).min()*100)

if __name__=="__main__":
    raw={s:load(s) for s in config.SNIPER_SYMBOLS}
    print(f"TP إجمالي مطلوب {GROSS*100:.3f}% (صافي 0.8%)\n")
    for tf,rule in (("1h","1h"),("15m","15min")):
        F={s:feats(resample(raw[s],rule)) for s in raw}
        print(f"───── {tf} ─────")
        rows=[]
        variants = {
          "capit_rsi":  [dict(r=r) for r in (15,20,25)],
          "capit_drop": [dict(d=d) for d in (0.02,0.03,0.05)],
          "capit_both": [dict(r=r,d=d) for (r,d) in ((20,0.02),(25,0.03),(15,0.02))],
        }
        for fam,plist in variants.items():
            for p,sl,hold in itertools.product(plist,(0.010,0.013,0.016,0.020),(24,48,96)):
                tr=[];va=[]
                for s,f in F.items():
                    c,o=f["c"],f["o"]
                    if fam=="capit_rsi":   m=(f["rsi"]<p["r"])&(c>o)
                    elif fam=="capit_drop":
                        ret1=np.r_[np.nan,np.diff(c)/c[:-1]]; m=(ret1<-p["d"])&(c>o)
                    else:
                        ret1=np.r_[np.nan,np.diff(c)/c[:-1]]; m=(f["rsi"]<p["r"])&(ret1<-p["d"])&(c>o)
                    m=m&~np.isnan(m)
                    r=sim(f,m,sl,hold)
                    if not r: continue
                    df=pd.DataFrame(r,columns=["t","net","reason"])
                    tr.append(df[df.t<T0]); va.append(df[(df.t>=T0)&(df.t<T1)])
                if not tr or not va: continue
                tr=pd.concat(tr); va=pd.concat(va)
                a,b=st(tr),st(va)
                if a and b: rows.append((fam,p,sl,hold,a,b))
        rows.sort(key=lambda r:r[4]["pf"],reverse=True)
        print(f"{'variant':12s} {'SL':>5s} {'hold':>4s} | {'n':>4s} {'WR':>5s} {'PF':>5s} {'net':>8s} | {'n':>4s} {'WR':>5s} {'PF':>5s}")
        for fam,p,sl,hold,a,b in rows[:10]:
            print(f"{fam:12s} {sl*100:4.1f}% {hold:4d} | {a['n']:4d} {a['wr']:5.1f} {a['pf']:5.2f} {a['net']:+8.1f} | {b['n']:4d} {b['wr']:5.1f} {b['pf']:5.2f}")
        # عتبة التعادل
        print(f"  عتبة التعادل عند SL={rows[0][2]:.1%}: WR >= {(rows[0][2]+0.0024)/(rows[0][2]+0.008)*100:.1f}%")
