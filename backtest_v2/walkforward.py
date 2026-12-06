"""Walk-Forward: نوافذ متدحرجة 6 أشهر — هل الميزة مستقرة أم انحدار صدفة؟"""
import sys
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config
from backtest_v2.capit_sim import load, prep, entry_mask
from backtest_v2.refine import sim, st

if __name__=="__main__":
    F={s:prep(load(s)) for s in config.SNIPER_SYMBOLS}
    for name, cfg in (
        ("NF2 thr4 f40 SL12 h32/h16", dict(thr=0.040, frac1=0.4, sl=0.12, h1=32, h2=16)),
        ("NF3 thr3.5 f40 SL12 h48/h16", dict(thr=0.035, frac1=0.4, sl=0.12, h1=48, h2=16)),
        ("NF4 thr3.0 f40 SL12 h48/h16", dict(thr=0.030, frac1=0.4, sl=0.12, h1=48, h2=16)),
    ):
        parts=[]
        for s,f in F.items():
            m=entry_mask(f,"v1",thr=cfg["thr"])
            r=sim(f,m,0.008,cfg["frac1"],cfg["sl"],cfg["h1"],cfg["h2"])
            if r: parts.append(pd.DataFrame(r,columns=["t","net","reason","bars"]))
        x=pd.concat(parts).sort_values("t").reset_index(drop=True)
        x["dt"]=pd.to_datetime(x.t,unit="ms")
        x["win"]=x.dt.dt.to_period("6M")
        wins=[]
        for w,g in x.groupby("win"):
            s=st(g)
            if s and s["n"]>=5: wins.append((str(w),s["pf"],s["net"],s["n"]))
        pfs=[p for _,p,_,_ in wins]
        print(f"\n{name}: {len(wins)} نصف-سنة")
        print("  PF لكل نافذة:", " ".join(f"{p:.1f}" for p in pfs))
        print(f"  ≥1.0: {sum(1 for p in pfs if p>=1.0)}/{len(pfs)} | ≥1.3: {sum(1 for p in pfs if p>=1.3)}/{len(pfs)} | وسيط PF={np.median(pfs):.2f}")
