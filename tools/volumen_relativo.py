"""Volumen relativo (media de las últimas 5 sesiones / media de las 20 anteriores) en el último año.

Uso: python tools/volumen_relativo.py   (solo lectura, sin API)
Parte 1: foto actual de los valores en cartera del torneo 1.
Parte 2: qué pasó 5 y 10 sesiones después de cada señal, con y sin volumen alto, restando SPY.
         Se mide en esos valores y en toda la lista (los de cartera están elegidos a posteriori).
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from torneo.indicators import rsi, sma  # noqa: E402

SURFISTA = ["REGN", "FFIV", "FTNT", "CSCO", "PANW", "DIS", "ANET"]   # DIS y ANET: compra pendiente
CONTRARIAN = ["MDT", "CAH", "BLK", "CSX", "GPN", "KDP", "TRV", "CB", "CL", "LLY"]
ALTO, BAJO = 1.2, 0.8


def tabla(df: pd.DataFrame, spy: pd.Series) -> pd.DataFrame:
    c, v = df.Close, df.Volume.astype(float)
    t = pd.DataFrame(index=df.index)
    t["vr5"] = v.rolling(5).mean() / v.shift(5).rolling(20).mean()
    t["vr1"] = v / v.shift(1).rolling(20).mean()
    t["d5"] = c / c.shift(5) - 1
    t["ruptura"] = c > df.High.rolling(20).max().shift()
    t["sobreventa"] = (rsi(c, 2) < 10) & (c > sma(c, 200))
    s = spy.reindex(df.index).ffill()
    for h in (5, 10):
        t[f"f{h}"] = (c.shift(-h) / c - 1) - (s.shift(-h) / s - 1)
    return t


def resumen(t: pd.DataFrame, titulo: str) -> None:
    sube, baja = t.d5 > 0, t.d5 <= 0
    casos = [("Todas las sesiones", t.vr5.notna()),
             ("5 sesiones subiendo, volumen alto", sube & (t.vr5 >= ALTO)),
             ("5 sesiones subiendo, volumen bajo", sube & (t.vr5 <= BAJO)),
             ("5 sesiones bajando, volumen alto", baja & (t.vr5 >= ALTO)),
             ("5 sesiones bajando, volumen bajo", baja & (t.vr5 <= BAJO)),
             ("Ruptura de 20 días, volumen del día alto (>= 1,5)", t.ruptura & (t.vr1 >= 1.5)),
             ("Ruptura de 20 días, volumen del día normal", t.ruptura & (t.vr1 > BAJO) & (t.vr1 < 1.5)),
             ("Ruptura de 20 días, volumen del día bajo (<= 0,8)", t.ruptura & (t.vr1 <= BAJO)),
             ("RSI2 < 10 sobre media 200, volumen alto (>= 1,5)", t.sobreventa & (t.vr1 >= 1.5)),
             ("RSI2 < 10 sobre media 200, volumen normal", t.sobreventa & (t.vr1 > BAJO) & (t.vr1 < 1.5)),
             ("RSI2 < 10 sobre media 200, volumen bajo (<= 0,8)", t.sobreventa & (t.vr1 <= BAJO))]
    print(f"\n== {titulo} ==\ncaso;n;fechas;exceso5_%;gana5_%;exceso10_%;gana10_%")
    for nombre, m in casos:
        x = t[m & t.f10.notna()]
        if len(x) == 0:
            print(f"{nombre};0;0;;;;")
            continue
        print(f"{nombre};{len(x)};{x.index.nunique()};{100 * x.f5.mean():+.2f};{100 * (x.f5 > 0).mean():.0f};"
              f"{100 * x.f10.mean():+.2f};{100 * (x.f10 > 0).mean():.0f}")


def analizar(precios: dict, spy: pd.Series, lista: list[str]) -> None:
    fin = spy.index[-1]
    ini = fin - pd.DateOffset(years=1)
    tablas = {}
    for k, df in precios.items():
        t = tabla(df, spy)
        tablas[k] = t[t.index > ini]
    print(f"Datos hasta {fin:%d/%m/%Y}\n\n== Foto actual ==\nanalista;ticker;vr5;vr1;precio5_%;max_vr5_año;sesiones_vr5_alto")
    for quien, ts in (("Surfista", SURFISTA), ("Contrarian", CONTRARIAN)):
        for k in ts:
            if k not in tablas:
                print(f"{quien};{k};SIN DATOS")
                continue
            t = tablas[k]
            u = t.iloc[-1]
            print(f"{quien};{k};{u.vr5:.2f};{u.vr1:.2f};{100 * u.d5:+.1f};{t.vr5.max():.2f};{int((t.vr5 >= ALTO).sum())}")
    cartera = [tablas[k] for k in SURFISTA + CONTRARIAN if k in tablas]
    resumen(pd.concat(cartera), f"Los {len(cartera)} valores en cartera")
    todos = [tablas[k] for k in lista if k in tablas]
    resumen(pd.concat(todos), f"Comparación: toda la lista ({len(todos)} valores)")


def main() -> None:
    import yfinance as yf

    with open(Path(__file__).with_name("lista275.csv"), encoding="utf-8") as f:
        lista = [r["ticker"] for r in csv.DictReader(f)]
    tickers = sorted(set(lista + SURFISTA + CONTRARIAN + ["SPY"]))
    raw = yf.download(tickers, period="2y", auto_adjust=True, group_by="ticker", progress=False)
    precios = {t: raw[t].dropna(subset=["Close", "Volume"]) for t in tickers if t in raw.columns.get_level_values(0)}
    precios = {t: d for t, d in precios.items() if len(d) > 30}
    if "SPY" not in precios:
        sys.exit("Yahoo no devolvió SPY")
    analizar(precios, precios.pop("SPY").Close, lista)


if __name__ == "__main__":
    main()
