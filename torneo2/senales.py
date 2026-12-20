"""Señales obligatorias: qué se puede comprar y qué hay que vender. Aquí no opina nadie."""
from __future__ import annotations

import numpy as np
import pandas as pd

from torneo import config as base
from torneo.indicators import adx, atr, macd, rsi, sma


def ficha(df: pd.DataFrame) -> dict:
    """Indicadores del último día de un valor, sin redondear."""
    c, hi = df.Close, macd(df.Close)[2]
    s20, sd, a = sma(c, 20), c.rolling(20).std(), atr(df)
    rup = c > df.High.rolling(20).max().shift()
    cruce = (hi > 0) & (hi.shift() <= 0)
    senal = np.flatnonzero((rup | cruce).to_numpy())
    f = {"close": c.iloc[-1], "sma20": s20.iloc[-1], "sma50": sma(c, 50).iloc[-1],
         "sma200": sma(c, 200).iloc[-1], "adx14": adx(df).iloc[-1], "atr": a.iloc[-1],
         "macd_hist": hi.iloc[-1], "rsi2": rsi(c, 2).iloc[-1], "rsi14": rsi(c).iloc[-1],
         "pct_b": ((c - (s20 - 2 * sd)) / (4 * sd)).iloc[-1],
         "chg_1d_pct": 100 * (c.iloc[-1] / c.iloc[-2] - 1), "chg_20d_pct": 100 * (c.iloc[-1] / c.iloc[-21] - 1),
         "ruptura_hoy": bool(rup.iloc[-1]),
         "sesiones_desde_senal": int(len(c) - 1 - senal[-1]) if len(senal) else 999,
         "volumen_usd": (c * df.Volume).rolling(20).mean().iloc[-1]}
    f = {k: (float(v) if isinstance(v, (float, np.floating)) else v) for k, v in f.items()}
    f["atr_pct"] = 100 * f["atr"] / f["close"]
    f["macd_atr"] = f["macd_hist"] / f["atr"]
    f["salto_atr"] = f["chg_1d_pct"] / f["atr_pct"]
    f["sobre_sma200_pct"] = 100 * (f["close"] / f["sma200"] - 1)
    return f


# condición -> (nombre, se cumple, se queda cerca)
def condiciones(met: str, f: dict) -> list[tuple[str, bool, bool]]:
    if met == "A":
        n = f["sesiones_desde_senal"]
        return [("precio > media de 50 > media de 200", f["close"] > f["sma50"] > f["sma200"], False),
                ("ADX14 > 25", f["adx14"] > 25, f["adx14"] > 22),
                ("ruptura o cruce del MACD en las 3 últimas sesiones", n <= 2, n <= 4),
                ("MACD de al menos 0,1 ATR", f["macd_atr"] >= 0.1, f["macd_atr"] > 0),
                ("sin salto de más de 1 ATR hoy", f["salto_atr"] <= 1, f["salto_atr"] <= 1.5)]
    return [("RSI2 < 10", f["rsi2"] < 10, f["rsi2"] < 15),
            ("al menos un 2 % sobre la media de 200", f["sobre_sma200_pct"] >= 2, f["sobre_sma200_pct"] > 0)]


def puntos(met: str, f: dict) -> float:
    """Orden de la lista: el mismo criterio que en el primer torneo."""
    if met == "A":
        return f["adx14"] + f["chg_20d_pct"] + 10 * f["ruptura_hoy"]
    return -f["rsi2"] - 20 * f["pct_b"]


def candidatos(met: str, fichas: dict, min_usd: float) -> tuple[list[str], list[tuple[str, str]]]:
    """(los que cumplen todo, los que fallan por poco en una sola condición con su nombre)."""
    ok, casi = [], []
    for t, f in fichas.items():
        if f["volumen_usd"] < min_usd or np.isnan(f["sma200"]):
            continue
        fallos = [(n, cerca) for n, vale, cerca in condiciones(met, f) if not vale]
        if not fallos:
            ok.append(t)
        elif len(fallos) == 1 and fallos[0][1]:
            casi.append((t, fallos[0][0]))
    ok.sort(key=lambda t: -puntos(met, fichas[t]))
    casi.sort(key=lambda x: -puntos(met, fichas[x[0]]))
    return ok[:base.MAX_CANDIDATES], casi


def salida(met: str, pos: dict, f: dict, clasico: bool = False) -> tuple[str, str] | None:
    """("stop" | "senal", motivo) si hay que vender. `pos` trae px (compra) y pico (cierre máximo)."""
    c = f["close"]
    if met == "A":
        stop = pos["pico"] - 2 * f["atr"]
        if c < stop:
            return "stop", f"stop de 2xATR: cierre {c:.2f} < {stop:.2f} (máximo {pos['pico']:.2f})"
        if c < f["sma50"]:
            return "senal", f"cierre {c:.2f} bajo la media de 50 ({f['sma50']:.2f})"
        if not clasico and f["adx14"] < 20:
            return "senal", f"ADX {f['adx14']:.1f} por debajo de 20"
        return None
    r = 100 * (c / pos["px"] - 1)
    if r <= -8:
        return "stop", f"stop del -8 %: {r:.1f} % desde la compra"
    if c > f["sma20"]:
        return "senal", f"objetivo cumplido: cierre {c:.2f} sobre la media de 20 ({f['sma20']:.2f})"
    if f["rsi14"] > 70:
        return "senal", f"RSI14 {f['rsi14']:.1f} por encima de 70"
    if c < f["sma200"]:
        return "senal", f"pierde la media de 200 ({f['sma200']:.2f})"
    return None


def semaforo(spy: pd.DataFrame, nombre: str = "SPY") -> tuple[str, str]:
    c = spy.Close
    p, s50, s200 = c.iloc[-1], sma(c, 50).iloc[-1], sma(c, 200).iloc[-1]
    sube = p > s50 > s200
    return ("A" if sube else "B",
            f"{nombre} {p:.2f}, media de 50 {s50:.2f}, media de 200 {s200:.2f}: "
            + ("al alza, compra como Surfista" if sube else "no está al alza, compra como Contrarian"))
