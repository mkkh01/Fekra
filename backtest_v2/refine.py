"""ضبط دقيق للتصميم C: نسبة TP1، الوقف، مدة الإبحار، عتبات الدخول — مع حماية صارمة من التوفيق."""
import sys, itertools, json
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config
from backtest_v2.capit_sim import load, prep, entry_mask

FEE, SLIP = 0.001, 0.0002
T0 = pd.Timestamp("2023-01-01").value//10**6
T1 = pd.Timestamp("2025-01-01").value//10**6

def gross_for(net): return (1+net)/((1-SLIP)**2*(1-FEE)**2) - 1

def sim(f, mask, tp1_net, frac1, sl_pct, hold1, hold2):
    """
    مرحلة 1 حتى TP1 أو SL أو hold1.
    مرحلة 2 (بعد TP1): تعادل عند الدخول أو خروج زمني بعد hold2 إضافية.
    """
    o,h,l,c,t=f["o"],f["h"],f["l"],f["c"],f["t"]
    gtp=gross_for(tp1_net); n=len(o); recs=[]; last=-10**9
    for i in np.where(mask)[0]:
        if i+1>=n or i<300 or i<=last: continue
        e=i+1; ep=o[e]*(1+SLIP); tp1=ep*(1+gtp); sl=ep*(1-sl_pct)
        end1=min(e+hold1,n); phase=0; j=e
        # مرحلة 1
        while j < end1:
            if l[j] <= sl:
                net = sl*(1-SLIP)*(1-FEE)/(ep*(1+FEE))-1
                recs.append((t[e],net,"SL",j-e)); last=j; phase=1; break
            if h[j] >= tp1:
                phase=2; break
            j+=1
        if phase==1: continue
        if phase==0:   # انتهت مدة المرحلة 1 دون حدث
            j=end1-1
            net=c[j]*(1-SLIP)*(1-FEE)/(ep*(1+FEE))-1
            recs.append((t[e],net,"TIME1",j-e)); last=j; continue
        # مرحلة 2: TP1 تحقق عند j
        leg1 = tp1*(1-SLIP)*(1-FEE)/(ep*(1+FEE))-1
        end2=min(j+hold2,n); k=j+1; exit_px=None; rsn="TIME2"
        if frac1>=1.0:
            recs.append((t[e], leg1, "TP1", j-e)); last=j; continue
        while k<end2:
            if l[k] <= ep:
                exit_px=ep*(1-SLIP); rsn="BE"; break
            k+=1
        if exit_px is None: exit_px=c[end2-1] if end2>j+1 else c[j]
        leg2 = exit_px*(1-FEE)/(ep*(1+FEE))-1
        net = frac1*leg1+(1-frac1)*leg2
        recs.append((t[e],net,"TP1+"+rsn if rsn=="BE" else "TP1+TIME", (end2-1)-e)); last=end2-1
    return recs

def st(x):
    if len(x)<10: return None
    w=x[x.net>0]; gl=-x[x.net<=0].net.sum(); eq=(1+x.net).cumprod()
    d=(x.t.max()-x.t.min())/86400000
    return dict(n=len(x),wr=len(w)/len(x)*100,net=float(x.net.sum()*100),
        pf=float(w.net.sum()/gl) if gl>1e-12 else 99.,
        dd=float((eq/eq.cummax()-1).min()*100),avg=float(x.net.mean()*100),
        tpd=len(x)/max(d,1))

if __name__=="__main__":
    F={s:prep(load(s)) for s in config.SNIPER_SYMBOLS}
    print("ready")
    rows=[]
    for thr, frac1, sl, h1, h2 in itertools.product(
            (0.025,0.030,0.040), (0.4,0.5,0.6), (0.06,0.08,0.12), (32,48,64), (16,32,64)):
        tr=[];va=[]
        for s,f in F.items():
            m=entry_mask(f,"v1",thr=thr)
            r=sim(f,m,0.008,frac1,sl,h1,h2)
            if not r: continue
            df=pd.DataFrame(r,columns=["t","net","reason","bars"])
            tr.append(df[df.t<T0]); va.append(df[(df.t>=T0)&(df.t<T1)])
        if not tr or not va: continue
        a,b=st(pd.concat(tr)),st(pd.concat(va))
        if not(a and b): continue
        rows.append(dict(thr=thr,frac1=frac1,sl=sl,h1=h1,h2=h2,a=a,b=b))
    rows.sort(key=lambda r:r["a"]["pf"]*0.5+r["b"]["pf"]*0.5, reverse=True)
    print(f"\n{'thr':>5s} {'f1':>4s} {'SL':>5s} {'h1':>3s} {'h2':>3s} | {'n':>5s} {'WR':>5s} {'PF':>5s} {'net':>9s} {'DD':>6s} {'t/d':>5s} | {'n':>5s} {'WR':>5s} {'PF':>5s} {'net':>9s}")
    for r in rows[:18]:
        a,b=r["a"],r["b"]
        print(f"{r['thr']*100:4.1f}% {r['frac1']:4.1f} {r['sl']*100:4.1f}% {r['h1']:3d} {r['h2']:3d} | "
              f"{a['n']:5d} {a['wr']:5.1f} {a['pf']:5.2f} {a['net']:+9.1f} {a['dd']:6.1f} {a['tpd']:5.2f} | "
              f"{b['n']:5d} {b['wr']:5.1f} {b['pf']:5.2f} {b['net']:+9.1f}")
    json.dump(rows[:40], open("/home/user/fekra/backtest_v2/refine_out.json","w"), indent=1, default=float)
