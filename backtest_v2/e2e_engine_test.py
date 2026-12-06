"""
اختبار شامل من طرف لطرف: المحرك الإنتاجي الفعلي (PaperEngine + evaluate_capitulation)
على 32 عملة × 9 سنوات، بمنهجية القرار-على-شمعة-مغلقة والتنفيذ-على-التالي.
يقارن النتائج بما أثبته البحث NF3. أي انحراف = خطأ في المحرك.
"""
import sys
from pathlib import Path
import numpy as np, pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config
from app.strategy_v2 import SpotV2Config, evaluate_capitulation, trend_context
from app.paper_v2 import PaperEngine
from backtest_v2.daily_scan import resample, feats
from backtest_v2.research import load

BAR = 15 * 60 * 1000
T_VAL = pd.Timestamp("2023-01-01").value // 10**6
T_TEST = pd.Timestamp("2025-01-01").value // 10**6

def load15(sym):
    d = np.load(f"/home/user/.cache/klines15m/{sym}.npz")
    return pd.DataFrame({k: d[k] for k in "tohlcv"})

def simulate_symbol(sym, cfg: SpotV2Config, equity: float = 100.0):
    df = load15(sym)
    df = df.rename(columns={"t": "open_time", "o": "open", "h": "high",
                            "l": "low", "c": "close", "v": "volume"}).astype(
        {"open_time": "int64"})
    if len(df) < 400:
        return []
    engine = PaperEngine(cfg, equity)
    # الاتجاه 4H يُحسب مرة واحدة — لا تسرب لأنه يستخدم شموعاً مكتملة فقط
    bull = trend_context(df, cfg)
    closes = df["close"].values
    lows = df["low"].values
    highs = df["high"].values
    opens = df["open"].values
    times = df["open_time"].values
    n = len(df)
    records = []
    i = 260
    while i < n - 1:
        # 1) معالجة الشمعة المكتملة i على الصفقات المفتوحة (i هي شمعة أحدث من الدخول)
        bar = (int(times[i]), float(opens[i]), float(highs[i]),
               float(lows[i]), float(closes[i]))
        closed_before = len(engine.closed)
        engine.on_bar(sym, bar)
        for t in engine.closed[closed_before:]:
            records.append((t.entry_time_ms, t.exit_time_ms, t.net_pct,
                            t.reason, t.net_usd))
        # 2) إشارة على الشمعة المكتملة i → تنفيذ عند افتتاح i+1
        window = df.iloc[:i + 1]
        sig = evaluate_capitulation(window, cfg, bull.iloc[:i + 1])
        if sig.ok and engine.can_open(sym, int(times[i])):
            fill_ref = float(opens[i + 1])          # دخول عند افتتاح الشمعة التالية
            engine.try_open(sym, fill_ref, sig.tp1_price, sig.sl_price,
                            f"E2E:{i}", int(times[i]))   # الزمن = لحظة الإشارة
        i += 1
    return records

if __name__ == "__main__":
    cfg = SpotV2Config()
    print(f"المحرك الإنتاجي | TP1 صافي {cfg.tp1_net*100:.1f}% | "
          f"SL {cfg.stop_loss_pct*100:.0f}% | hold {cfg.max_hold_bars}")
    allr = []
    for k, sym in enumerate(config.V2_SYMBOLS):
        try:
            rs = simulate_symbol(sym, cfg)
        except Exception as e:
            print(f"  {sym}: ERR {e}")
            continue
        allr += rs
        if (k + 1) % 8 == 0:
            print(f"  ... {k+1}/32 عملة | صفقات حتى الآن: {len(allr)}", flush=True)
    r = pd.DataFrame(allr, columns=["t_entry", "t_exit", "net_pct", "reason", "net_usd"])
    r["t"] = r["t_entry"]
    print(f"\nإجمالي الصفقات من محرك الإنتاج: {len(r)}")
    def st(x):
        if len(x) < 5: return None
        w = x[x.net_usd > 0]
        gl = -x[x.net_usd <= 0].net_usd.sum()
        glp = -x[x[x.net_usd <= 0].index].net_pct.sum() if False else None
        return dict(
            n=len(x), wr=len(w) / len(x) * 100,
            net=x.net_pct.sum() * 100,
            pf=(w.net_usd.sum() / gl) if gl > 1e-12 else 99.0,
            wr_money=len(w) / len(x) * 100)
    for tag, lo, hi in (("تدريب 2017-2022", 0, T_VAL),
                        ("تحقق 2023-2024", T_VAL, T_TEST),
                        ("🔒 اختبار 2025-2026", T_TEST, 10**15),
                        ("الكلي", 0, 10**15)):
        x = r[(r.t >= lo) & (r.t < hi)]
        s = st(x)
        if s:
            print(f"  {tag:18s} n={s['n']:4d} WR={s['wr']:5.1f}% "
                  f"PF={s['pf']:5.2f} صافي تراكمي={s['net']:+8.1f}%")
    r.to_csv("/home/user/fekra/backtest_v2/e2e_trades.csv", index=False)
