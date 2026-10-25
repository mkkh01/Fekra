"""اختبار حاسم: هل نسبة الفوز 90% تأتي من ذكاء الإشارة أم من نسبة TP/SL فقط؟
نقارن أفضل الإعدادات بدخول عشوائي تماماً بنفس التكرار ونفس TP/SL."""
import sys, json
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
exec(open(Path(__file__).parent / "tp05_search.py").read().split('def _one(args):')[0])

def run_random(rate, tp, sl, seed=7, mc=4):
    rng = np.random.default_rng(seed); parts = []
    for s in SYMS:
        d = DATA[s]; n = d["t"].size
        sig = np.zeros(n, np.int8)
        m = rng.random(n) < rate
        sig[m] = np.where(rng.random(m.sum()) < 0.5, 1, -1); sig[:250] = 0
        tr = simulate(d, sig, tp=tp, sl=sl); tr["sym"] = s; parts.append(tr)
    return portfolio(pd.concat(parts, ignore_index=True), mc)

def show(label, tr):
    for fee, fl in ((0.0, "بلا عمولة"), (0.0004, "maker 0.02%x2"), (0.0010, "taker 0.05%x2"), (0.0020, "spot 0.10%x2")):
        s = summarize(tr, fee, T0, T_END)
        print(f"{label:34s} {fl:14s} trades/day={s['per_day']:5.2f} WR={s['wr']:5.1f}% net={s['net']:+9.1f}%  PF={s['pf']:.2f}")
    print()

if __name__ == "__main__":
    print("التعادل النظري (دخول عشوائي): WR = SL/(TP+SL) → TP0.5/SL5 =", round(5/5.5*100, 1), "%\n")
    best = dict(bb=2.0, ov=20.0, vol=0.0, trend=True, confirm=False)
    show("SIGNAL bb2.0 rsi20 trend tp0.5 sl5", run(best, tp=0.005, sl=0.05))
    show("RANDOM entries tp0.5 sl5", run_random(0.0004, 0.005, 0.05))
    cur = dict(bb=2.8, ov=18.0, vol=1.15, trend=True, confirm=True)
    show("CURRENT SNIPER tp0.75 sl5", run(cur, tp=0.0075, sl=0.05))
    show("RANDOM entries tp0.75 sl5", run_random(0.0004, 0.0075, 0.05))
    show("CURRENT SNIPER tp0.5 sl5", run(cur, tp=0.005, sl=0.05))
