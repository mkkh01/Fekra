"""استراتيجية حصاد الانجراف: دخول على الهبوط الحاد، خروج زمني (أو وقف كارثة واسع)."""
import sys, itertools, json
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config
from backtest_v2.capit_sim import load, prep, entry_mask

FEE, SLIP = 0.001, 0.0002
T0 = pd.Timestamp("2023-01-01").value//10**6
T1 = pd.Timestamp("2025-01-01").value//10**6

def sim_time(f, mask, sl_pct, hold, tp_net=None, cooldown=0):
    o,h,l,c,t = f["o"],f["h"],f["l"],f["c"],f["t"]
    gtp = ((1+tp_net)/((1-SLIP)**2*(1-FEE)**2)-1) if tp_net else None
    n=len(o); recs=[]; last=-10**9
    for i in np.where(mask)[0]:
        if i+1>=n or i<300: continue
        if i <= last + cooldown: continue
        e=i+1; ep=o[e]*(1+SLIP)
        sl = ep*(1-sl_pct) if sl_pct else None
        tp = ep*(1+gtp) if gtp else None
        end=min(e+hold,n); hit=None
        for j in range(e,end):
            if sl is not None and l[j]<=sl: hit=(j,"SL",sl); break
            if tp is not None and h[j]>=tp: hit=(j,"TP",tp); break
        j,rs,px = hit if hit else (end-1,"TIME",c[end-1])
        recs.append((t[e],(px*(1-SLIP)*(1-FEE))/(ep*(1+FEE))-1,rs,j-e)); last=j
    return recs

def st(x):
    if len(x)<20: return None
    w=x[x.net>0]; gl=-x[x.net<=0].net.sum(); eq=(1+x.net).cumprod()
    d=(x.t.max()-x.t.min())/86400000
    return dict(n=len(x),wr=len(w)/len(x)*100,net=x.net.sum()*100,
                pf=float(w.net.sum()/gl) if gl>1e-12 else 99.,
                dd=float((eq/eq.cummax()-1).min()*100), avg=x.net.mean()*100,
                tpd=len(x)/max(d,1), med=float(x.net.median()*100))

if __name__=="__main__":
    syms = config.SNIPER_SYMBOLS
    F = {s: prep(load(s)) for s in syms}
    print("ready")
    rows=[]
    for thr in (0.018, 0.020, 0.025, 0.030):
        for sl, hold, cd in itertools.product((0, 0.05, 0.08, 0.12), (16, 24, 32, 48, 64), (0, 8)):
            tr=[];va=[];te=[]
            for s,f in F.items():
                m = entry_mask(f, "v1", thr=thr)
                r = sim_time(f, m, sl, hold, None, cd)
                if not r: continue
                df=pd.DataFrame(r,columns=["t","net","reason","bars"])
                tr.append(df[df.t<T0]); va.append(df[(df.t>=T0)&(df.t<T1)]); te.append(df[df.t>=T1])
            if not tr or not va or not te: continue
            a,b,z = st(pd.concat(tr)), st(pd.concat(va)), st(pd.concat(te))
            if not(a and b and z): continue
            rows.append(dict(thr=thr, sl=sl, hold=hold, cd=cd, a=a,b=b,z=z))
    # PF للاختبار المخفي غير مستخدم في الترتيب
    rows.sort(key=lambda r: r["a"]["pf"]*0.5+r["b"]["pf"]*0.5, reverse=True)
    print(f"\n{'thr':>5s} {'SL':>5s} {'hd':>3s} {'cd':>3s} | {'n':>5s} {'WR':>5s} {'PF':>5s} {'net':>9s} {'DD':>6s} {'t/d':>5s} | {'n':>4s} {'WR':>5s} {'PF':>5s} {'net':>8s} | {'n':>4s} {'WR':>5s} {'PF':>5s} {'net':>8s}")
    for r in rows[:20]:
        a,b,z=r["a"],r["b"],r["z"]
        print(f"{r['thr']*100:4.1f}% {r['sl']*100 if r['sl'] else 0:4.1f}% {r['hold']:3d} {r['cd']:3d} | "
              f"{a['n']:5d} {a['wr']:5.1f} {a['pf']:5.2f} {a['net']:+9.1f} {a['dd']:6.1f} {a['tpd']:5.2f} | "
              f"{b['n']:4d} {b['wr']:5.1f} {b['pf']:5.2f} {b['net']:+8.1f} | "
              f"{z['n']:4d} {z['wr']:5.1f} {z['pf']:5.2f} {z['net']:+8.1f}")
    json.dump(rows, open("/home/user/fekra/backtest_v2/time_out.json","w"), indent=1, default=float)
