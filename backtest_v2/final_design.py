"""
التصميم النهائي: Capitulation Drift + TP جزئي صافٍ 0.5% محسوب بدقة بعد كل التكاليف
+ وقف تعادل بعد TP1 + إبحار الباقي للخروج الزمني. اختبار استقرار سنة بسنة.
"""
import sys, json
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config
from backtest_v2.capit_sim import load, prep, entry_mask

FEE, SLIP = 0.001, 0.0002
T0 = pd.Timestamp("2023-01-01").value//10**6
T1 = pd.Timestamp("2025-01-01").value//10**6

def gross_for(net):
    """سعر التحرك الإجمالي اللازم لتحقيق صافي net بعد عمولة+انزلاق الجانبين."""
    return (1+net)/((1-SLIP)**2*(1-FEE)**2) - 1

def sim_split(f, mask, tp1_net, frac1, sl_pct, hold, be_after_tp=True):
    """تنفيذ: 50% عند TP1، الباقي عند الخروج الزمني؛ وقف تعادل بعد TP1 اختياري."""
    o,h,l,c,t = f["o"],f["h"],f["l"],f["c"],f["t"]
    gtp = gross_for(tp1_net) if tp1_net else None
    n=len(o); recs=[]; last=-10**9
    for i in np.where(mask)[0]:
        if i+1>=n or i<300 or i<=last: continue
        e=i+1; ep=o[e]*(1+SLIP)
        tp1 = ep*(1+gtp) if gtp else None
        sl = ep*(1-sl_pct)
        end=min(e+hold,n)
        # الجولة 1: البحث عن TP1 أو SL
        leg1_px=None; leg1_reason=None; exit_j=None
        armed = False
        for j in range(e,end):
            if l[j] <= (ep if armed else sl):
                leg1_px = ep*(1-SLIP) if armed else sl*(1-SLIP)
                leg1_reason = "BE" if armed else "SL"
                exit_j = j; break
            if tp1 and h[j] >= tp1:
                leg1_px = tp1*(1-SLIP); leg1_reason="TP1"
                if frac1 >= 1.0:
                    exit_j=j; break
                armed = be_after_tp
                # نتحول لمرحلة الإبحار فوراً بعد TP1
                leg2_start = j; leg2_px=None; leg2_reason="TIME"; exit_j=None
                for k in range(j+1, end):
                    if armed and l[k] <= ep:
                        leg2_px = ep*(1-SLIP); leg2_reason="BE"; exit_j=k; break
                if exit_j is None:
                    exit_j = end-1
                    leg2_px = c[end-1]
                px_net = frac1*(leg1_px*(1-FEE)/(ep*(1+FEE))-1) + (1-frac1)*(leg2_px*(1-FEE)/(ep*(1+FEE))-1)
                recs.append((t[e], px_net, leg1_reason+"+"+leg2_reason, exit_j-e)); last=exit_j
                break
        else:
            # لم يحدث شيء داخل النافذة — خروج زمني
            exit_j = end-1
            px_net = c[end-1]*(1-SLIP)*(1-FEE)/(ep*(1+FEE)) - 1
            if tp1 is None or h[e:end].max() < tp1:
                recs.append((t[e], px_net, "TIME", exit_j-e)); last=exit_j
            continue
        if leg1_reason in ("SL","BE") and exit_j is not None:
            px_net = leg1_px*(1-FEE)/(ep*(1+FEE)) - 1
            recs.append((t[e], px_net, leg1_reason, exit_j-e)); last=exit_j
    return recs

def st(x):
    if len(x)<5: return None
    w=x[x.net>0]; gl=-x[x.net<=0].net.sum(); eq=(1+x.net).cumprod()
    return dict(n=len(x),wr=len(w)/len(x)*100,net=float(x.net.sum()*100),
                pf=float(w.net.sum()/gl) if gl>1e-12 else 99.,
                dd=float((eq/eq.cummax()-1).min()*100), avg=float(x.net.mean()*100))

def yearly(x):
    x = x.copy(); x["y"] = pd.to_datetime(x.t, unit="ms").dt.year
    out={}
    for y, g in x.groupby("y"):
        s=st(g)
        if s: out[int(y)]=s
    return out

if __name__=="__main__":
    syms = config.SNIPER_SYMBOLS
    F = {s: prep(load(s)) for s in syms}
    print("ready\n")
    designs = {
        "A: خروج زمني فقط (SL12%)":       dict(tp1_net=None, frac1=0, sl_pct=0.12, hold=64),
        "B: 50%@TP0.5 + إبحار + تعادل":   dict(tp1_net=0.005, frac1=0.5, sl_pct=0.12, hold=64),
        "C: 50%@TP0.8 + إبحار + تعادل":   dict(tp1_net=0.008, frac1=0.5, sl_pct=0.12, hold=64),
        "D: 100%@TP0.5 فقط":              dict(tp1_net=0.005, frac1=1.0, sl_pct=0.12, hold=64),
        "E: 50%@TP0.5 + إبحار بلا تعادل": dict(tp1_net=0.005, frac1=0.5, sl_pct=0.12, hold=64, be_after_tp=False),
    }
    for name, kw in designs.items():
        parts=[]
        for s,f in F.items():
            m = entry_mask(f, "v1", thr=0.030)
            r = sim_split(f, m, **kw)
            if r: parts.append(pd.DataFrame(r, columns=["t","net","reason","bars"]))
        x = pd.concat(parts)
        a = st(x[x.t<T0]); b = st(x[(x.t>=T0)&(x.t<T1)]); z = st(x[x.t>=T1])
        print(f"\n═══ {name} ═══")
        for tag,ss in (("تدريب 17-22",a),("تحقق 23-24",b),("اختبار 25-26",z)):
            print(f"  {tag:12s} n={ss['n']:5d} WR={ss['wr']:5.1f}% PF={ss['pf']:5.2f} "
                  f"net={ss['net']:+9.1f}% avg={ss['avg']:+.3f}% DD={ss['dd']:6.1f}%")
        print("  سنة بسنة (PF):", {y: round(v["pf"],2) for y,v in yearly(x).items()})
        print("  أسباب الخروج:", dict(x.reason.value_counts()))
