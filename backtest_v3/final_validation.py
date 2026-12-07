"""
التحقق النهائي الشامل — محرك v2 بالإعداد المحسّن (TP1=15%).
يقيس كل معايير الحكم: WR، تردد يومي، أرباح/خسائر، PF، DD، متوسط الربح/الخسارة،
الأداء حسب حالة السوق، والاستقرار السنوي — مع تقسيم صارم train/val/test.
"""
import sys, json
import numpy as np, pandas as pd
sys.path.insert(0, ".")
from app import config
from backtest_v3.common import load_tf, features, FEE, SLIP

T0 = pd.Timestamp("2023-01-01").value//10**6
T1 = pd.Timestamp("2025-01-01").value//10**6
COST = 1-(1-SLIP)**2*(1-FEE)**2
def gross(net): return (1+net)*((1+SLIP)*(1+FEE))/((1-SLIP)*(1-FEE))-1

FRAC1 = 0.15          # الإعداد المحسّن
TP_NET = 0.008
SL = 0.12
HOLD = 48
VOL_MIN = 0.5

def sim(f):
    o,h,l,c,t=f["o"],f["h"],f["l"],f["c"],f["t"]; n=len(o)
    TP=gross(TP_NET); BEP=(1+SLIP)*(1+FEE)/((1-SLIP)*(1-FEE))-1
    mask=np.nan_to_num(f["ret1"],nan=0.0)<=-0.035
    vol=np.nan_to_num(f["atr_rank"],nan=0.5)
    bull=f["bull"]; adx=f["adx"]
    recs=[]; last=-10**9
    for i in np.where(mask)[0]:
        if i+1>=n or i<300 or i<=last or vol[i]<VOL_MIN: continue
        e=i+1; ep=o[e]*(1+SLIP)*(1+FEE)
        tp=ep*(1+TP); slp=ep*(1-SL); bep=ep*(1+BEP)
        end=min(e+HOLD,n); j=e; done=False
        while j<end:
            if l[j]<=slp:
                recs.append((t[e],-SL-COST,"SL",bull[i],adx[i],vol[i])); last=j; done=True; break
            if h[j]>=tp:
                leg1=FRAC1*((tp*(1-SLIP)*(1-FEE))/ep-1)
                k=j+1; leg2=None; rs="TP+BE"
                while k<end:
                    if l[k]<=bep: leg2=(bep*(1-SLIP)*(1-FEE))/ep-1; break
                    k+=1
                if leg2 is None:
                    k=end-1; leg2=(c[k]*(1-SLIP)*(1-FEE))/ep-1; rs="TP+TIME"
                recs.append((t[e],leg1+(1-FRAC1)*leg2,rs,bull[i],adx[i],vol[i])); last=k; done=True; break
            j+=1
        if done: continue
        k=end-1
        recs.append((t[e],(c[k]*(1-SLIP)*(1-FEE))/ep-1,"TIME",bull[i],adx[i],vol[i])); last=k
    return recs

def full_stats(x, label, capital=100.0, risk=0.03):
    if len(x)<10: return None
    P = capital*risk/SL          # حجم المركز
    n=len(x); w=x[x.net>0]; l=x[x.net<=0]
    gp=w.net.sum()*P; gl=-l.net.sum()*P
    days=max((x.t.max()-x.t.min())/86400000,1)
    eq=pd.Series(1+x.net*risk/SL).cumprod()
    dd=(eq/np.maximum.accumulate(eq)-1).min()*100
    return dict(label=label, n=n, wr=len(w)/n*100, tpd=n/days,
                gp=gp, gl=gl, net=gp-gl,
                pf=(gp/gl) if gl>1e-9 else 99.0,
                dd=dd, avgwin=w.net.mean()*P if len(w) else 0,
                avgloss=l.net.mean()*P if len(l) else 0,
                center=P, final_cap=float(capital*eq.iloc[-1]) if len(eq) else capital)

if __name__=="__main__":
    rows=[]
    for sym in config.V2_SYMBOLS:
        f=features(load_tf(sym))
        for r in sim(f):
            rows.append((r[0],r[1],r[2],r[3],r[4],r[5],sym))
    r=pd.DataFrame(rows, columns=["t","net","reason","bull","adx","vol","sym"])
    print(f"الإعداد: TP1 صافي {TP_NET*100:.1f}% ({FRAC1*100:.0f}% من المركز) | SL {SL*100:.0f}% | "
          f"hold {HOLD} ({HOLD*15//60}h) | فلتر تقلب >{VOL_MIN}")
    print(f"رأس المال: $100 | مخاطرة 3% | المركز ${100*0.03/SL:.2f}\n")

    print("═"*92)
    print(f"{'الفترة':20s} {'صفقات':>6s} {'WR':>6s} {'tr/day':>7s} {'أرباح$':>8s} {'خسائر$':>8s} "
          f"{'صافي$':>8s} {'PF':>5s} {'DD%':>7s} {'avgW$':>7s} {'avgL$':>7s}")
    print("═"*92)
    out={}
    for tag, lo, hi in (("تدريب 2017-2022",0,T0),("تحقق 2023-2024",T0,T1),
                        ("🔒 اختبار 2025-2026",T1,10**15),("الكلي",0,10**15)):
        x=r[(r.t>=lo)&(r.t<hi)]
        s=full_stats(x, tag)
        if not s: continue
        out[tag]=s
        print(f"{tag:20s} {s['n']:6d} {s['wr']:5.1f}% {s['tpd']:7.2f} "
              f"{s['gp']:7.2f} {s['gl']:8.2f} {s['net']:8.2f} {s['pf']:5.2f} "
              f"{s['dd']:6.1f}% {s['avgwin']:6.2f} {s['avgloss']:6.2f}")
    print("═"*92)

    # الاستقرار السنوي
    r["yr"]=pd.to_datetime(r.t,unit="ms").dt.year
    print(f"\nالاستقرار السنوي:")
    print(f"{'سنة':>6s} {'صفقات':>6s} {'WR':>6s} {'PF':>5s} {'صافي$':>8s}")
    for yr,g in r.groupby("yr"):
        if len(g)<10: continue
        s=full_stats(g,str(yr))
        print(f"{yr:6d} {s['n']:6d} {s['wr']:5.1f}% {s['pf']:5.2f} {s['net']:8.2f}")

    # الأداء حسب حالة السوق
    print(f"\nالأداء حسب حالة السوق (كل الفترات):")
    def regime(row):
        if row["adx"]<18: return "عرضي (ADX<18)"
        return "صاعد" if row["bull"]>0 else "هابط"
    r["regime"]=r.apply(regime,axis=1)
    print(f"{'الحالة':16s} {'صفقات':>6s} {'WR':>6s} {'PF':>5s} {'صافي$':>8s}")
    for rg,g in r.groupby("regime"):
        s=full_stats(g,rg)
        if s: print(f"{rg:16s} {s['n']:6d} {s['wr']:5.1f}% {s['pf']:5.2f} {s['net']:8.2f}")

    json.dump({k:{kk:float(vv) if isinstance(vv,(int,float,np.floating)) else vv
                  for kk,vv in v.items()} for k,v in out.items()},
              open("backtest_v3/final_validation.json","w"), indent=1, default=float)
