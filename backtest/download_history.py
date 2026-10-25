"""تنزيل شموع 15m التاريخية الكاملة من أرشيف بينانس الرسمي (data.binance.vision)."""
import io, os, sys, zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np, pandas as pd, requests
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config

OUT = Path("/home/user/.cache/klines15m"); OUT.mkdir(parents=True, exist_ok=True)
URL = "https://data.binance.vision/data/spot/monthly/klines/{s}/15m/{s}-15m-{y}-{m:02d}.zip"
MONTHS = [(y, m) for y in range(2017, 2027) for m in range(1, 13) if (y, m) <= (2026, 9)]
sess = requests.Session()

def fetch(args):
    s, y, m = args
    try:
        r = sess.get(URL.format(s=s, y=y, m=m), timeout=30)
        if r.status_code != 200:
            return None
        z = zipfile.ZipFile(io.BytesIO(r.content))
        df = pd.read_csv(z.open(z.namelist()[0]), header=None, usecols=range(6))
        if not str(df.iloc[0, 0]).isdigit():   # header row in some files
            df = df.iloc[1:]
        return df.astype(float).to_numpy()
    except Exception as e:
        print("ERR", s, y, m, e, flush=True); return None

def symbol(s):
    f = OUT / f"{s}.npz"
    if f.exists():
        return s, int(np.load(f)["t"].size)
    with ThreadPoolExecutor(12) as ex:
        parts = [p for p in ex.map(fetch, [(s, y, m) for y, m in MONTHS]) if p is not None]
    a = np.vstack(parts)
    t = a[:, 0]; t = np.where(t > 1e14, t / 1000, t)     # 2025+ files use microseconds
    order = np.argsort(t); a = a[order]; t = t[order]
    keep = np.r_[True, np.diff(t) > 0]
    np.savez_compressed(f, t=t[keep].astype("int64"), o=a[keep, 1], h=a[keep, 2],
                        l=a[keep, 3], c=a[keep, 4], v=a[keep, 5])
    return s, int(keep.sum())

if __name__ == "__main__":
    for s in config.SNIPER_SYMBOLS:
        s, n = symbol(s)
        print(f"{s:12s} {n:7d} bars  ({n/96/365:.1f} y)", flush=True)
