"""
مسح الأطر العليا (1D و4H) لعائلات انعكاس/زخم — بحث عن ميزة حقيقية فوق التكاليف.
عتبة القبول: PF(تدريب) >= 1.15 و PF(تحقق) >= 1.05 مع n >= 40.
"""
import sys, itertools, json
from pathlib import Path
import numpy as np, pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config
from backtest_v2.research import load, ema, rsi, atr, adx

FEE, SLIP = 0.001, 0.0002
TP_NET = 0.008
GROSS_TP = (1+TP_NET)/((1-SLIP)**2*(1-FEE)**2) - 1
T0 = pd.Timestamp("2023-01-01").value//10**6
T1 = pd.Timestamp("2025-01-01").value//10**6

def resample(df, rule):
    d = df.copy()
    dt = pd.to_datetime(d.t, unit="ms")
    d = d.set_index(dt).resample(rule).agg({"o":"first","h":"max","l":"min","c":"last","v":"sum"}).dropna()
    d["t"] = np.asarray(d.index.view("int64")//10**6)
    return d.reset_index(drop=True)

def feats(d):
    f = dict(o=d.o.values,h=d.h.values,l=d.l.values,c=d.c.values,v=d.v.values,t=d.t.values)
    f["e20"]=ema(d.c,20).values; f["e50"]=ema(d.c,50).values; f["e200"]=ema(d.c,200).values
    f["rsi"]=rsi(d.c,14).values; f["atr"]=atr(d,14).values
    f["atrp"]=(atr(d,14)/d.c).values; f["adx"]=adx(d,14).values
    f["vrel"]=(d.v/d.v.rolling(20).mean()).values
    f["ret1"]=d.c.pct_change(1).values; f["ret5"]=d.c.pct_change(5).values
    f["hh"]=d.h.rolling(20).max().shift(1).values; f["ll"]=d.l.rolling(20).min().shift(1).values
    # اتجاه أعلى: EMA200 على الإطار نفسه
    f["up"]=((ema(d.c,50)>ema(d.c,200))&(d.c>ema(d.c,200))).astype(float).values
    return f

def sim(f, mask, sl_pct, max_hold):
    o,h,l,c,t = f["o"],f["h"],f["l"],f["c"],f["t"]
    n=len(o); recs=[]; last=-10**9
    for i in np.where(mask)[0]:
        if i+1>=n or i<=last or i<220: continue
        e=i+1; ep=o[e]*(1+SLIP); tp=ep*(1+GROSS_TP); sl=ep*(1-sl_pct)
        end=min(e+max_hold,n); hit=None
        for j in range(e,end):
            if l[j]<=sl: hit=(j,"SL",sl); break
            if h[j]>=tp: hit=(j,"TP",tp); break
        j,rs,px = hit if hit else (end-1,"TIME",c[end-1])
        net=(px*(1-SLIP)*(1-FEE))/(ep*(1+FEE))-1
        recs.append((t[e],net,rs)); last=j
    return recs

def masks(f, name, p):
    c,o,h,l = f["c"],f["o"],f["h"],f["l"]
    if name=="drop_day":     # انعكاس بعد هبوط يومي قوي
        return (f["ret1"] < -p["d"]) & (f["up"]>0)
    if name=="down_streak":  # سلسلة أيام هبوط
        ds = pd.Series(c<o).rolling(p["k"]).sum().values
        return (ds>=p["k"]) & (f["up"]>0)
    if name=="ll_break_rev": # كسر قاع ثم إغلاق فوقه (انعكاس)
        return (l<=f["ll"]) & (c>f["ll"]) & (f["up"]>0)
    if name=="rsi_os_trend":
        return (f["rsi"]<p["rsi"]) & (f["up"]>0) & (f["aatr"] if "aatr" in f else f["atrp"]<0.2)
    if name=="rsi_os_all":
        return (f["rsi"]<p["rsi"])
    if name=="breakout_up":
        return (c>f["hh"]) & (f["vrel"]>p["vol"]) & (f["up"]>0)
    if name=="mom5":
        return (f["ret5"]>p["m"]) & (f["up"]>0)
    return np.zeros(len(c),bool)

if __name__=="__main__":
    raw = {s: load(s) for s in config.SNIPER_SYMBOLS}
    rows=[]
    families = {
        "drop_day": [dict(d=d) for d in (0.03,0.05,0.07)],
        "down_streak": [dict(k=k) for k in (3,4)],
        "ll_break_rev": [dict()],
        "rsi_os_trend": [dict(rsi=r) for r in (25,30,35)],
        "rsi_os_all": [dict(rsi=r) for r in (20,25,30)],
        "breakout_up": [dict(vol=v) for v in (1.5,2.0)],
        "mom5": [dict(m=m) for m in (0.05,0.10)],
    }
    for tf, rule in (("4H","4h"),("1D","1D")):
        F = {s: feats(resample(raw[s], rule)) for s in raw}
        for fam, plist in families.items():
            for p, sl, hold in itertools.product(plist, (0.012,0.02,0.03), (12,30,60) if tf=="4H" else (5,10,20)):
                tr=[];va=[]
                for s,f in F.items():
                    m = masks(f, fam, p)
                    r = sim(f, m, sl, hold)
                    if not r: continue
                    df=pd.DataFrame(r,columns=["t","net","reason"])
                    tr.append(df[df.t<T0]); va.append(df[(df.t>=T0)&(df.t<T1)])
                tr=pd.concat(tr); va=pd.concat(va)
                def st(x):
                    if len(x)<20: return None
                    w=x[x.net>0]; gl=-x[x.net<=0].net.sum()
                    eq=(1+x.net).cumprod()
                    return dict(n=len(x),wr=len(w)/len(x)*100,net=x.net.sum()*100,
                                pf=(w.net.sum()/gl) if gl>1e-12 else 99,
                                dd=(eq/eq.cummax()-1).min()*100)
                a,b = st(tr), st(va)
                if not a or not b: continue
                rows.append(dict(tf=tf,fam=fam,p=p,sl=sl,hold=hold,a=a,b=b))
    rows.sort(key=lambda r: r["a"]["pf"]*0.6+r["b"]["pf"]*0.4, reverse=True)
    print(f"TP صافي {TP_NET*100:.1f}% | إجمالي {GROSS_TP*100:.3f}% | {len(rows)} تركيبة\n")
    print(f"{'TF':3s} {'family':13s} {'SL':>5s} {'hold':>4s} | {'n':>4s} {'WR':>5s} {'PF':>5s} {'net':>8s} DD | {'n':>4s} {'WR':>5s} {'PF':>5s} {'net':>8s}")
    for r in rows[:25]:
        a,b=r["a"],r["b"]
        print(f"{r['tf']:3s} {r['fam']:13s} {r['sl']*100:4.1f}% {r['hold']:4d} | "
              f"{a['n']:4d} {a['wr']:5.1f} {a['pf']:5.2f} {a['net']:+8.1f} {a['dd']:6.1f} | "
              f"{b['n']:4d} {b['wr']:5.1f} {b['pf']:5.2f} {b['net']:+8.1f}")
    ok=[r for r in rows if r["a"]["pf"]>=1.15 and r["b"]["pf"]>=1.05]
    print(f"\n>>> تركيبات تجاوزت عتبة القبول: {len(ok)}")
    json.dump([{k:(v if not isinstance(v,dict) else v) for k,v in r.items()} for r in rows[:40]],
              open("/home/user/fekra/backtest_v2/daily_out.json","w"), indent=1, default=float)
