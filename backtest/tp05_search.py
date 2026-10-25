"""
بحث شامل عن إعدادات SNIPER بهدف TP=0.5% تحقق صفقة يومياً على الأقل مع Win Rate >= 90%.

منهجية مضادة للإفراط في التخصيص (overfitting):
  * TRAIN  : من بداية البيانات حتى 2023-12-31  → نختار الإعدادات هنا فقط
  * TEST   : 2024-01-01 → 2026-09-30            → نتحقق على بيانات لم يرها البحث
"""
import itertools, sys, time, json
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config
from backtest.tp05_engine import load, indicators, signals, simulate, portfolio, summarize

ms = lambda s: int(pd.Timestamp(s, tz="UTC").value // 1_000_000)
T0, T_SPLIT, T_END = ms("2017-08-01"), ms("2024-01-01"), ms("2026-10-01")
SYMS = config.SNIPER_SYMBOLS

print("loading...", flush=True)
DATA = {s: load(s) for s in SYMS}
IND = {s: indicators(DATA[s]) for s in SYMS}
print("bars total:", sum(d["t"].size for d in DATA.values()), flush=True)


def run(p, tp=0.005, sl=0.05, slip=0.0002, max_hold=0, mc=4):
    parts = []
    for s in SYMS:
        sig = signals(DATA[s], IND[s], **p)
        tr = simulate(DATA[s], sig, tp=tp, sl=sl, slip=slip, max_hold=max_hold)
        tr["sym"] = s
        parts.append(tr)
    return portfolio(pd.concat(parts, ignore_index=True), mc)


def row(label, tr, fee_rt):
    a = summarize(tr, fee_rt, T0, T_SPLIT); b = summarize(tr, fee_rt, T_SPLIT, T_END)
    return dict(label=label, **{f"tr_{k}": v for k, v in a.items()}, **{f"te_{k}": v for k, v in b.items()})


def _one(args):
    bb, ov, vol, trend, conf, sl, mh = args
    p = dict(bb=bb, ov=ov, vol=vol, trend=trend, confirm=conf)
    tr = run(p, tp=0.005, sl=sl, max_hold=mh)
    return row(json.dumps(dict(p, sl=sl, mh=mh)), tr, 0.0010)


if __name__ == "__main__":
    FEE = 0.0010   # 0.05% لكل جهة (عمولة taker) — الانزلاق محسوب داخل المحاكاة 0.02% لكل جهة
    out = []
    t = time.time()
    # 1) الإعداد الحالي بالأهداف المختلفة
    cur = dict(bb=2.8, ov=18.0, vol=1.15, trend=True, confirm=True)
    for tp in (0.0075, 0.005):
        out.append(row(f"CURRENT tp={tp*100:.2f}%", run(cur, tp=tp), FEE))
    print(pd.DataFrame(out)[["label", "tr_n", "tr_per_day", "tr_wr", "tr_net", "te_n", "te_per_day", "te_wr", "te_net"]].round(2).to_string(), flush=True)
    print(f"[{time.time()-t:.0f}s]", flush=True)

    # 2) شبكة البحث مع TP = 0.5%
    grid = list(itertools.product(
        [2.0, 2.2, 2.4, 2.6, 2.8],          # bb
        [15.0, 20.0, 25.0, 30.0],           # rsi ov
        [0.0, 1.0, 1.5],                    # vol
        [True, False],                      # trend
        [True, False],                      # confirm
        [0.03, 0.05],                       # sl
        [0, 96],                            # max hold (0 / 24h)
    ))
    print("grid size", len(grid), flush=True)
    from multiprocessing import Pool
    with Pool(2) as pool:
        res = []
        for k, r in enumerate(pool.imap_unordered(_one, grid, chunksize=4)):
            res.append(r)
            if k % 40 == 0:
                print(f"  {k}/{len(grid)} [{time.time()-t:.0f}s]", flush=True)
    df = pd.DataFrame(res)
    df.to_csv("/home/user/Fekra/backtest/tp05_grid.csv", index=False)
    print("saved grid", flush=True)
