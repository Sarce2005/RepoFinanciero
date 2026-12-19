"""Comprueba valores posibles para ampliar la lista: sesiones de historia y volumen en dólares.

Uso: python tools/candidatas.py TICKER [TICKER ...]
"""
import sys

import pandas as pd
import yfinance as yf

t = sys.argv[1:]
raw = yf.download(t, period="2y", group_by="ticker", auto_adjust=True, threads=True, progress=False)
filas = []
for x in t:
    df = raw[x].dropna(subset=["Close"]) if x in raw.columns.get_level_values(0) else pd.DataFrame()
    if df.empty:
        print("SIN DATOS", x)
        continue
    filas.append((x, len(df), str(df.index[0].date()), str(df.index[-1].date()),
                  (df.Close * df.Volume).tail(20).mean() / 1e6))
for f in sorted(filas, key=lambda f: -f[-1]):
    print("VALOR %s sesiones %d desde %s hasta %s volumen20d %.0f M$" % f)
