"""
تحليل أوضاع السوق: هل يمكن ربحياً في أي وضع؟
يقسم كل شمعة إلى وضع سوق، ويقيس التوقع الحقيقي في كل وضع.
"""
import sys
import numpy as np, pandas as pd
sys.path.insert(0, ".")
from app import config
from backtest_v3.common import load_tf, features, signals, FEE, SLIP

T0 = pd.Timestamp("2023-01-01").value//10**6
COST = 1 - (1-SLIP)**2*(1-FEE)**2

def mode_series(f):
    """تصنيف حالة السوق: اتجاه (bull/bear) × تقلب (hi/lo) — بلا تسرب."""
    c = f["c"]; bull = f["bull"]
    m = np.where(bull > 0, "bull", "bear")
    # وضع العرضي: ADX منخفض
    sideways = f["adx"] < 18
    m = np.where(sideways, "side", m)
    vol = np.where(f["atr_rank"] > 0.5, "hi", "lo")
    return np.char.add(np.char.add(m, "_"), vol)

if __name__=="__main__":
    HO = [4, 8, 16, 32]
    print(f"التكاليف: {COST*100:.2f}% | إشارة: هبوط >=1.5% | توقع = متوسط العائد الخام - التكاليف\n")
    print(f"{'mode':10s} {'n':>8s} | " + "".join(f"h={h:<3d}".rjust(12) for h in HO))
    agg={}
    for sym in config.V2_SYMBOLS:
        f = features(load_tf(sym))
        mm = mode_series(f)
        sig = signals(f)["capit15"]
        idx = np.where(sig)[0]
        for h in HO:
            ok = idx[idx+h < f["n"]]
            if len(ok)==0: continue
            fwd = f["c"][ok+h]/f["c"][ok]-1
            s = pd.Series(fwd, index=mm[ok])
            for k,g in s.groupby(level=0):
                agg.setdefault((k,h),[]).append(g.values)
    print()
    allkeys = sorted({k for k,_ in agg})
    for k in allkeys:
        row=f"{k:10s} "
        n = sum(len(np.concatenate(agg[(k,h)])) for h in HO if (k,h) in agg)
        row += f"{n:8d} | "
        for h in HO:
            v = np.concatenate(agg[(k,h)]) if (k,h) in agg else np.array([])
            if len(v)==0: row += "      —     "; continue
            mean = v.mean()*1e4
            t = mean/(v.std(ddof=1)/np.sqrt(len(v))*1e4) if len(v)>5 else 0
            row += f"{mean:+6.1f}bp t={t:4.1f}".rjust(12)
        print(row)
