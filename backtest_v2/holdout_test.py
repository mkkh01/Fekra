"""اختبار نهائي على البيانات المخفية + استقرار سنة بسنة + عينات شهرية."""
import sys
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config
from backtest_v2.capit_sim import load, prep, entry_mask
from backtest_v2.refine import sim, st

T0 = pd.Timestamp("2023-01-01").value//10**6
T1 = pd.Timestamp("2025-01-01").value//10**6

CFG = [
    dict(thr=0.040, frac1=0.4, sl=0.12, h1=48, h2=16, name="NF1: thr4% f40 SL12 h48/h16"),
    dict(thr=0.040, frac1=0.4, sl=0.12, h1=32, h2=16, name="NF2: thr4% f40 SL12 h32/h16"),
    dict(thr=0.035, frac1=0.4, sl=0.12, h1=48, h2=16, name="NF3: thr3.5% f40 SL12 h48/h16"),
]
if __name__=="__main__":
    F={s:prep(load(s)) for s in config.SNIPER_SYMBOLS}
    for cfg in CFG:
        parts=[]
        for s,f in F.items():
            m=entry_mask(f,"v1",thr=cfg["thr"])
            r=sim(f,m,0.008,cfg["frac1"],cfg["sl"],cfg["h1"],cfg["h2"])
            if r: parts.append(pd.DataFrame(r,columns=["t","net","reason","bars"]))
        x=pd.concat(parts).sort_values("t")
        print(f"\n{'='*70}\n{cfg['name']}")
        for tag,xx in (("تدريب 2017-2022",x[x.t<T0]),("تحقق 2023-2024",x[(x.t>=T0)&(x.t<T1)]),
                       ("🔒 اختبار 2025-2026",x[x.t>=T1]),("الكلي",x)):
            s=st(xx)
            print(f"  {tag:20s} n={s['n']:5d} WR={s['wr']:5.1f}% PF={s['pf']:5.2f} "
                  f"net={s['net']:+9.1f}% avg={s['avg']:+.3f}% DD={s['dd']:6.1f}% t/d={s['tpd']:.2f}")
        x["y"]=pd.to_datetime(x.t,unit="ms").dt.year
        print("  PF سنوي:", {int(y): round(st(g)["pf"],2) for y,g in x.groupby("y") if len(g)>=10})
        x["m"]=pd.to_datetime(x.t,unit="ms").dt.to_period("M")
        mo=x.groupby("m").net.sum()
        print(f"  أشهر رابحة: {(mo>0).mean()*100:.1f}% من {len(mo)} شهر | أسوأ شهر: {mo.min()*100:+.1f}% | أفضل: {mo.max()*100:+.1f}%")
        # إعادة استخدام رأس المال: الأثر على 100$
        eq=(1+x[x.t>=T1].net).cumprod()
        print(f"  100$ على الاختبار المخفي -> ${100*eq.iloc[-1]:.2f} (بمركب كامل)")
        if cfg is CFG[0]:
            x.to_csv("/home/user/fekra/backtest_v2/trades_holdout.csv", index=False)
