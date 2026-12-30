"""Saltos bruscos de precio (1 o 2 días) según su volumen relativo. 5 años (los 2 últimos y los 3 anteriores por separado), lista de 275.

Uso: python tools/saltos_volumen.py   (solo lectura, sin API)
Salto: 1 día >= 1,5 ATR; 2 días >= 1,5*raíz(2) ATR (ATR14 hasta la víspera del salto).
Volumen: media de los días del salto / media de las 20 sesiones anteriores.
"Deshecho": algún cierre de las N sesiones siguientes vuelve al cierre previo al salto.
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from torneo.indicators import atr, sma  # noqa: E402


def eventos(t: str, df: pd.DataFrame, spy: pd.Series, medias: set) -> list[dict]:
    c, v = df.Close, df.Volume.astype(float)
    a, s50, s200 = atr(df), sma(c, 50), sma(c, 200)
    s = spy.reindex(df.index).ffill()
    ini = df.index[-1] - pd.DateOffset(years=5)
    out = []
    for dias in (1, 2):
        mov = (c - c.shift(dias)) / a.shift(dias)
        vr = v.rolling(dias).mean() / v.shift(dias).rolling(20).mean()
        ultimo = -99
        for i in range(220, len(df)):
            m = mov.iloc[i]
            if df.index[i] <= ini or not abs(m) >= 1.5 * np.sqrt(dias) or i - ultimo < dias:
                continue
            if any(d in medias for d in df.index[i - dias + 1:i + 1]) or not np.isfinite(vr.iloc[i]):
                continue
            ultimo, k = i, i - dias
            signo = np.sign(m)
            tend = 1 if c.iloc[k] > s50.iloc[k] > s200.iloc[k] else -1 if c.iloc[k] < s50.iloc[k] < s200.iloc[k] else 0
            e = {"ticker": t, "fecha": df.index[i], "dias": dias, "dir": "sube" if signo > 0 else "baja",
                 "vol": "bajo" if vr.iloc[i] <= 0.8 else "alto" if vr.iloc[i] >= 1.5 else "normal",
                 "tam": abs(m) / np.sqrt(dias),
                 "tend": "sin tendencia" if tend == 0 else "a favor" if tend == signo else "en contra"}
            for h in (5, 10):
                if i + h < len(df):
                    e[f"des{h}"] = float((signo * (c.iloc[i + 1:i + h + 1] - c.iloc[k]) <= 0).any())
                    e[f"sig{h}"] = 100 * signo * ((c.iloc[i + h] / c.iloc[i] - 1) - (s.iloc[i + h] / s.iloc[i] - 1))
            out.append(e)
    return out


def tabla(e: pd.DataFrame, titulo: str) -> None:
    print(f"\n== {titulo} ==\nvolumen;n;fechas;tam_ATR;deshecho5_%;deshecho10_%;sigue5_%;sigue10_%")
    for vol in ("bajo", "normal", "alto"):
        x = e[(e.vol == vol) & e.des10.notna()]
        if len(x) == 0:
            print(f"{vol};0")
            continue
        print(f"{vol};{len(x)};{x.fecha.nunique()};{x.tam.median():.2f};{100 * x.des5.mean():.0f};"
              f"{100 * x.des10.mean():.0f};{x.sig5.mean():+.2f};{x.sig10.mean():+.2f}")


def diferencia(e: pd.DataFrame, col: str) -> str:
    """% deshecho con volumen bajo menos con alto; intervalo del 95 % remuestreando fechas."""
    x = e[e.vol.isin(["bajo", "alto"]) & e[col].notna()]
    g = x.groupby(["fecha", "vol"])[col].agg(["sum", "count"]).unstack(fill_value=0)
    if g.shape[1] < 4:
        return "sin casos"
    m = np.column_stack([g[("sum", "bajo")], g[("count", "bajo")], g[("sum", "alto")], g[("count", "alto")]])
    rng = np.random.default_rng(1)
    r = [m[rng.integers(0, len(m), len(m))].sum(0) for _ in range(2000)]
    d = [100 * (a / b - c / d_) for a, b, c, d_ in r if b and d_]
    t = m.sum(0)
    return f"{100 * (t[0] / t[1] - t[2] / t[3]):+.1f} puntos [{np.percentile(d, 2.5):+.1f}, {np.percentile(d, 97.5):+.1f}]"


def rupturas(t: str, df: pd.DataFrame, spy: pd.Series, medias: set) -> pd.DataFrame:
    c, v = df.Close, df.Volume.astype(float)
    s = spy.reindex(df.index).ffill()
    vr = v / v.shift().rolling(20).mean()
    x = pd.DataFrame({"fecha": df.index, "vr": vr.values,
                      "exc10": (100 * ((c.shift(-10) / c - 1) - (s.shift(-10) / s - 1))).values})
    m = (c > df.High.rolling(20).max().shift()).values & (df.index > df.index[-1] - pd.DateOffset(years=5))
    x = x[m & ~x.fecha.isin(medias)].dropna()
    x["vol"] = np.where(x.vr <= 0.8, "bajo", np.where(x.vr >= 1.5, "alto", "normal"))
    return x


def analizar(precios: dict, spy: pd.Series) -> None:
    vr = pd.DataFrame({t: d.Volume / d.Volume.shift().rolling(20).mean() for t, d in precios.items()})
    medias = set(vr.index[vr.median(axis=1) < 0.6])
    e = pd.DataFrame([x for t, d in precios.items() for x in eventos(t, d, spy, medias)])
    print(f"Datos hasta {spy.index[-1]:%d/%m/%Y}; {len(precios)} valores; sesiones excluidas por volumen "
          f"general bajo: {', '.join(f'{d:%d/%m/%y}' for d in sorted(medias) if d > spy.index[-1] - pd.DateOffset(years=5))}")
    corte = spy.index[-1] - pd.DateOffset(years=2)
    r = pd.concat([rupturas(t, d, spy, medias) for t, d in precios.items()], ignore_index=True)
    for nombre, m, rm in (("3 AÑOS NO MIRADOS", e.fecha <= corte, r.fecha <= corte),
                          ("2 años ya mirados", e.fecha > corte, r.fecha > corte),
                          ("5 años", e.fecha.notna(), r.fecha.notna())):
        print(f"\n######## {nombre}")
        for dias in (1, 2):
            for sentido in ("sube", "baja"):
                x = e[m & (e.dias == dias) & (e["dir"] == sentido)]
                tabla(x, f"{dias} día(s), {sentido}")
                print(f"bajo - alto, deshecho10: {diferencia(x, 'des10')}")
                print(f"bajo - alto, deshecho10, tamaño parecido: {diferencia(x[x.tam < 2.5], 'des10')}")
                tabla(x[x.tam < 2.5], f"{dias} día(s), {sentido}, tamaño parecido")
        y = r[rm]
        print("\n== Rupturas de 20 días ==\nvolumen;n;exceso10_%;gana10_%")
        for vol in ("bajo", "normal", "alto"):
            z = y[y.vol == vol]
            print(f"{vol};{len(z)};{z.exc10.mean():+.2f};{100 * (z.exc10 > 0).mean():.0f}")
        for otro in ("bajo", "normal"):
            print(f"alto - {otro}, exceso10: {dif_media(y, otro)}")


def dif_media(y: pd.DataFrame, otro: str) -> str:
    """Exceso medio con volumen alto menos con el otro grupo; intervalo del 95 % remuestreando meses."""
    g = y[y.vol.isin(["alto", otro])].groupby([y.fecha.dt.to_period("M"), "vol"]).exc10.agg(["sum", "count"]).unstack(fill_value=0)
    m = np.column_stack([g[("sum", "alto")], g[("count", "alto")], g[("sum", otro)], g[("count", otro)]])
    rng = np.random.default_rng(1)
    d = [a / b - c / n for a, b, c, n in (m[rng.integers(0, len(m), len(m))].sum(0) for _ in range(2000)) if b and n]
    t = m.sum(0)
    return f"{t[0] / t[1] - t[2] / t[3]:+.2f} puntos [{np.percentile(d, 2.5):+.2f}, {np.percentile(d, 97.5):+.2f}]"


def main() -> None:
    import yfinance as yf

    with open(Path(__file__).with_name("lista275.csv"), encoding="utf-8") as f:
        tickers = sorted({r["ticker"] for r in csv.DictReader(f)} | {"SPY"})
    raw = yf.download(tickers, period="10y", auto_adjust=True, group_by="ticker", progress=False)
    precios = {t: raw[t].dropna(subset=["Close", "Volume"]) for t in tickers if t in raw.columns.get_level_values(0)}
    precios = {t: d for t, d in precios.items() if len(d) > 230}
    if "SPY" not in precios:
        sys.exit("Yahoo no devolvió SPY")
    analizar(precios, precios.pop("SPY").Close)


if __name__ == "__main__":
    main()
