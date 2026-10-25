import sys
from pathlib import Path
import pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
exec(open(Path(__file__).parent / "tp05_search.py").read().split('def _one(args):')[0])
cfgs = {"CURRENT tp0.75": (dict(bb=2.8, ov=18.0, vol=1.15, trend=True, confirm=True), 0.0075),
        "DAILY  tp0.50": (dict(bb=2.0, ov=20.0, vol=0.0, trend=True, confirm=False), 0.005)}
for name, (p, tp) in cfgs.items():
    tr = run(p, tp=tp, sl=0.05)
    print(f"\n{name}  (رسوم futures taker 0.05%x2 + انزلاق 0.02%x2)")
    for y in range(2018, 2027):
        a, b = ms(f"{y}-01-01"), ms(f"{y+1}-01-01") if y < 2026 else T_END
        s = summarize(tr, 0.0010, a, b)
        if s["n"]:
            print(f"  {y}: trades={s['n']:5d} ({s['per_day']:5.2f}/day)  WR={s['wr']:5.1f}%  net={s['net']:+8.1f}%  PF={s['pf']:.2f}")
