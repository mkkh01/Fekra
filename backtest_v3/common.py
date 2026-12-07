"""أدوات مشتركة — بحث v3."""
import numpy as np, pandas as pd
from pathlib import Path

FEE, SLIP = 0.001, 0.0002
CACHE15 = Path("data/klines15m")
CACHE5 = Path("data/klines5m")

def load_tf(sym, tf="15m"):
    p = (CACHE15 if tf == "15m" else CACHE5) / f"{sym}.npz"
    return np.load(p)

def ema_np(x, n):
    a = 2/(n+1); out = np.empty_like(x); out[0]=x[0]
    for i in range(1,len(x)): out[i]=a*x[i]+(1-a)*out[i-1]
    return out

def rsi_np(x, n=14):
    d = np.diff(x, prepend=x[0]); up=np.maximum(d,0); dn=np.maximum(-d,0)
    a=1/n; ru=np.empty_like(x); rd=np.empty_like(x); ru[0]=up[0]; rd[0]=dn[0]
    for i in range(1,len(x)):
        ru[i]=a*up[i]+(1-a)*ru[i-1]; rd[i]=a*dn[i]+(1-a)*rd[i-1]
    return 100-100/(1+ru/np.where(rd==0,np.nan,rd))

def adx_np(h,l,c,n=14):
    up=np.diff(h,prepend=h[0]); dn=-np.diff(l,prepend=l[0])
    plus=np.where((up>dn)&(up>0),up,0.0); minus=np.where((dn>up)&(dn>0),dn,0.0)
    tr=np.maximum(h-l,np.maximum(np.abs(h-np.r_[np.nan,c[:-1]]),np.abs(l-np.r_[np.nan,c[:-1]])))
    atr=pd.Series(tr).ewm(alpha=1/n,adjust=False).mean().to_numpy()
    pdi=100*pd.Series(plus).ewm(alpha=1/n,adjust=False).mean().to_numpy()/atr
    mdi=100*pd.Series(minus).ewm(alpha=1/n,adjust=False).mean().to_numpy()/atr
    dx=100*np.abs(pdi-mdi)/np.where((pdi+mdi)==0,np.nan,pdi+mdi)
    return pd.Series(dx).ewm(alpha=1/n,adjust=False).mean().to_numpy()

def features(d):
    o,h,l,c,v,t = d["o"],d["h"],d["l"],d["c"],d["v"],d["t"]
    n=len(c); f=dict(o=o,h=h,l=l,c=c,v=v,t=t,n=n)
    f["ret1"]=np.r_[np.nan, np.diff(c)/c[:-1]]
    f["rsi2"]=rsi_np(c,2); f["rsi14"]=rsi_np(c,14)
    f["e20"]=ema_np(c,20); f["e50"]=ema_np(c,50); f["e200"]=ema_np(c,200)
    ma20=pd.Series(c).rolling(20).mean().to_numpy()
    sd20=pd.Series(c).rolling(20).std().to_numpy()
    f["bb_lo"]=ma20-2*sd20; f["bb_up"]=ma20+2*sd20; f["bbw"]=(4*sd20)/ma20
    f["vma"]=pd.Series(v).rolling(32).mean().to_numpy()
    f["vrel"]=v/np.where(f["vma"]==0,np.nan,f["vma"])
    tr=np.maximum(h-l, np.maximum(np.abs(h-np.r_[np.nan,c[:-1]]), np.abs(l-np.r_[np.nan,c[:-1]])))
    f["atr"]=pd.Series(tr).ewm(alpha=1/14,adjust=False).mean().to_numpy()
    f["atrp"]=f["atr"]/c
    f["atr_rank"]=pd.Series(f["atrp"]).rolling(480).apply(lambda a:(a[-1]>a[:-1]).mean(),raw=True).to_numpy()
    f["adx"]=adx_np(h,l,c)
    f["red3"]=pd.Series((c<o).astype(float)).rolling(3).sum().to_numpy()
    day_id = t//86400000
    dfd = pd.DataFrame({"d":day_id,"c":c}).groupby("d").agg(c=("c","last")).reset_index()
    e200d = ema_np(dfd.c.values, 200)
    bull_d = (dfd.c.values > e200d).astype(float)
    bull_d = pd.Series(bull_d).shift(1).fillna(0).values
    idx = pd.Series(np.arange(len(dfd)), index=dfd.d).reindex(day_id).ffill().values
    f["bull"] = np.where(np.isnan(idx),0,bull_d[np.nan_to_num(idx,nan=0).astype(int)])
    f["hh20"]=pd.Series(h).rolling(20).max().shift(1).to_numpy()
    f["ll20"]=pd.Series(l).rolling(20).min().shift(1).to_numpy()
    return f

def signals(f):
    c,o = f["c"],f["o"]
    out={}
    out["capit15"] = np.nan_to_num(f["ret1"],nan=0.0) <= -0.015
    out["capit20"] = np.nan_to_num(f["ret1"],nan=0.0) <= -0.020
    out["capit25"] = np.nan_to_num(f["ret1"],nan=0.0) <= -0.025
    out["rsi2_5"]  = f["rsi2"] < 5
    out["rsi2_10"] = f["rsi2"] < 10
    out["rsi14_25"]= f["rsi14"] < 25
    out["bb_lo"]   = c < f["bb_lo"]
    out["red3_bb"] = (f["red3"]>=3) & (c<f["bb_lo"])
    out["volclimax"]=(f["vrel"]>2.0)&(c<o)
    out["capit2_up"] = out["capit20"] & (f["bull"]>0)
    out["capit2_dn"] = out["capit20"] & (f["bull"]<=0)
    out["capit15_hi"]= out["capit15"] & (f["atr_rank"]>0.7)
    out["capit15_lo"]= out["capit15"] & (f["atr_rank"]<=0.7)
    out["mr_range"]  = (f["rsi14"]<28)&(f["adx"]<18)
    out["mr_trend"]  = (f["rsi14"]<32)&(f["adx"]>=18)&(c>f["e200"])
    out["squeeze_bo"]= (f["bbw"]<pd.Series(f["bbw"]).rolling(96).quantile(0.15).to_numpy()) & (c>f["bb_up"]) & (f["vrel"]>1.3)
    out["brk20"]     = (c>f["hh20"]) & (f["vrel"]>1.5)
    return {k: np.nan_to_num(np.asarray(v,dtype=float),nan=0).astype(bool) for k,v in out.items()}
