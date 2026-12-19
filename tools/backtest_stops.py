"""Prueba con 5 años de precios: stop de 2xATR frente a 3xATR en El Surfista.

Uso: python tools/backtest_stops.py [carpeta_salida]
No usa la API de Claude ni toca el torneo: sustituye el criterio del agente por reglas fijas.

Reglas simuladas
- Entrada: el cribado real del Surfista (15 mejores por puntuación). Entre ellos se elige AL AZAR,
  con las mismas 30 semillas para cada variante, para no confundir el efecto del stop con la suerte.
- Salida: stop desde el cierre máximo, o cierre bajo la SMA50. Se decide al cierre y se ejecuta a
  la apertura siguiente. 0,1 % de comisión por operación y 5 operaciones al día como máximo.
- Todo en USD y con precios ajustados (dividendos incluidos); el rival es SPY, también ajustado.
Límite importante: la lista de valores es la de noviembre de 2026, así que incluye a los que les
fue bien (sesgo de supervivencia). Sirve para comparar variantes, no para esperar esa rentabilidad.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from torneo import config  # noqa: E402
from torneo.indicators import adx, atr, macd, rsi, sma  # noqa: E402

ANOS, SEMILLAS, COM = 5, 30, config.COMMISSION
STOPS = {"2xATR": (2, 2), "3xATR": (3, 3), "3xATR, 2x si gana 8 %": (3, 2)}
# nombre -> (posiciones máximas, peso fijo o None, riesgo por operación)
TAMANOS = {"Actual: 10 pos., 6,5 %": (10, 0.065, None), "Nuevo: 12 pos., riesgo 0,65 %": (12, None, 0.0065)}
MIN_TURNOVER_USD = 22_000_000   # ~20 M EUR


def descargar(tickers: list[str]) -> dict[str, pd.DataFrame]:
    import yfinance as yf

    hoy = pd.Timestamp.now(tz="America/New_York").tz_localize(None).normalize()
    raw = yf.download(tickers, start=hoy - pd.DateOffset(years=ANOS, months=14), end=hoy,
                      group_by="ticker", auto_adjust=True, threads=True, progress=False)
    out = {}
    for t in tickers:
        if t in raw.columns.get_level_values(0):
            df = raw[t].dropna(subset=["Open", "High", "Low", "Close"]).copy()
            df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
            if len(df) > 210:
                out[t] = df
    return out


def preparar(precios: dict[str, pd.DataFrame], dias: pd.DatetimeIndex) -> dict[str, np.ndarray]:
    """Matrices día x valor con los indicadores del torneo."""
    col = {k: {} for k in ("open", "close", "atr", "sma20", "sma50", "sma200", "score", "compra_a", "compra_b")}
    for t, df in precios.items():
        c = df.Close
        s50, s200, s20 = sma(c, 50), sma(c, 200), sma(c, 20)
        ad, hist = adx(df), macd(c)[2]
        rup = c > df.High.rolling(20).max().shift()
        liq = (c * df.Volume).rolling(20).mean() >= MIN_TURNOVER_USD
        pct_b = (c - (s20 - 2 * c.rolling(20).std())) / (4 * c.rolling(20).std())
        vals = {"open": df.Open, "close": c, "atr": atr(df), "sma20": s20, "sma50": s50, "sma200": s200,
                "score": ad + 100 * (c / c.shift(20) - 1) + 10 * rup,
                "compra_a": ((c > s50) & (s50 > s200) & (ad > 25) & (rup | (hist > 0)) & liq).astype(float),
                "compra_b": ((c > s200) & ((rsi(c, 2) < 10) | (rsi(c) < 30) | (pct_b < 0)) & liq).astype(float)}
        for k, s in vals.items():
            col[k][t] = s.reindex(dias)
    return {k: pd.DataFrame(v).to_numpy(float) for k, v in col.items()}


def jugar(m: dict, dias, stop, tam, semilla: int) -> dict:
    """Una cartera completa. Devuelve la curva de valor y sus operaciones."""
    k_ini, k_fin = stop
    max_pos, fijo, riesgo = tam
    rng = np.random.default_rng(semilla)
    O, C, A = m["open"], m["close"], m["atr"]
    caja, valor, pos = 1.0, 1.0, {}
    vender, comprar = [], []
    curva, expo, ops, gan = [], [], [], {}
    for i in range(len(dias)):
        # 1) apertura: se ejecuta lo decidido ayer
        pend = []
        for j in vender:
            if np.isnan(O[i, j]):
                pend.append(j)
                continue
            p = pos.pop(j)
            caja += p["n"] * O[i, j] * (1 - COM)
            ops.append(100 * (O[i, j] / p["px"] - 1))
            gan.setdefault(j, []).append(p["n"] * (O[i, j] * (1 - COM) - p["px"] * (1 + COM)))
        for j, w in comprar:
            imp = min(w * valor, caja / (1 + COM))
            if j in pos or np.isnan(O[i, j]) or imp < 0.02 * valor or len(pos) >= max_pos:
                continue
            caja -= imp * (1 + COM)
            pos[j] = {"n": imp / O[i, j], "px": O[i, j], "pico": 0.0, "ult": O[i, j]}
        vender, comprar = pend, []
        # 2) cierre: valoración y salidas
        inv = 0.0
        for j, p in pos.items():
            c = C[i, j]
            if np.isnan(c):
                inv += p["n"] * p["ult"]
                continue
            p["ult"], p["pico"] = c, max(p["pico"], c)
            inv += p["n"] * c
            k = k_fin if p["pico"] >= 1.08 * p["px"] else k_ini
            if j not in vender and (c < p["pico"] - k * A[i, j] or c < m["sma50"][i, j]):
                vender.append(j)
        valor = caja + inv
        curva.append(valor)
        expo.append(inv / valor)
        # 3) entradas
        huecos = min(max_pos - len(pos) + len(vender), config.MAX_OPS_PER_DAY - len(vender))
        cand = np.flatnonzero(m["compra_a"][i] == 1)
        cand = cand[np.argsort(-m["score"][i, cand], kind="stable")][:config.MAX_CANDIDATES]
        cand = [j for j in cand if j not in pos]
        if huecos > 0 and cand:
            for j in rng.permutation(cand)[:huecos]:
                w = fijo or riesgo / (k_ini * A[i, j] / C[i, j])
                comprar.append((int(j), min(w, config.MAX_POSITION_WEIGHT)))
    return {"curva": np.array(curva), "expo": np.mean(expo), "ops": np.array(ops),
            "gan": gan, "abiertas": {j: p["n"] * (p["ult"] - p["px"] * (1 + COM)) for j, p in pos.items()}}


def tras_salida(m: dict, spy: np.ndarray, spy_o: np.ndarray, n: int = 10) -> pd.DataFrame:
    """Cada señal por separado (sin cartera): ¿qué hizo el valor n sesiones después de salir?"""
    filas = []
    O, C, A = m["open"], m["close"], m["atr"]
    T, N = C.shape
    for ag in ("A", "B"):
        for j in range(N):
            px = None
            for i in range(T - 1):
                c = C[i, j]
                if np.isnan(c) or np.isnan(O[i + 1, j]):
                    continue
                if px is None:
                    if m["compra_" + ag.lower()][i, j] == 1:
                        px, ent, pico = O[i + 1, j], i + 1, 0.0
                    continue
                if i < ent:
                    continue
                pico = max(pico, c)
                if ag == "A":
                    mot = "stop 2xATR" if c < pico - 2 * A[i, j] else "cierre bajo SMA50" if c < m["sma50"][i, j] else None
                else:
                    mot = ("stop -8 %" if c / px - 1 <= -0.08 else "objetivo SMA20" if c > m["sma20"][i, j]
                           else "pierde SMA200" if c < m["sma200"][i, j] else None)
                if mot:
                    f = i + 1 + n
                    if f < T and not np.isnan(C[f, j]):
                        r = 100 * (C[f, j] / O[i + 1, j] - 1)
                        filas.append((ag, mot, i + 1, 100 * (O[i + 1, j] / px - 1), r,
                                      r - 100 * (spy[f] / spy_o[i + 1] - 1)))
                    px = None
    return pd.DataFrame(filas, columns=["agente", "motivo", "dia", "op", "despues", "vs_spy"])


def caida(c: np.ndarray) -> float:
    return 100 * (c / np.maximum.accumulate(c) - 1).min()


def es(x, d=1, signo=True) -> str:
    return (f"{x:+.{d}f}" if signo else f"{x:.{d}f}").replace(".", ",")


def main(salida: Path | None, precios: dict | None = None):
    if precios is None:
        tickers = pd.read_csv(ROOT / "torneo" / "lista_fija.csv")["ticker"].tolist()
        precios = descargar(tickers + ["SPY"])
    spy = precios.pop("SPY")
    ini = spy.index[-1] - pd.DateOffset(years=ANOS)
    dias = spy.index[spy.index >= ini]
    m = preparar(precios, dias)
    sc, so = spy.Close.reindex(dias).to_numpy(), spy.Open.reindex(dias).to_numpy()
    anual = 252 / (len(dias) - 1)
    cagr = lambda c, b=1.0: 100 * ((c[-1] / b) ** anual - 1)  # noqa: E731
    out = ["# Surfista: stop de 2xATR frente a 3xATR", "",
           f"Del {dias[0]:%d/%m/%Y} al {dias[-1]:%d/%m/%Y}: {len(dias)} sesiones, {len(precios)} valores, "
           f"{SEMILLAS} carteras por variante.", "",
           "| Tamaño | Stop | Anual (mediana) | Peor y mejor cartera | Caída máx. | Invertido | Ventas | Ganadoras | Media por venta | Gana al de 2xATR |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    res = {}
    for tn, tam in TAMANOS.items():
        for sn, st in STOPS.items():
            r = res[tn, sn] = [jugar(m, dias, st, tam, s) for s in range(SEMILLAS)]
            g, ops = [cagr(x["curva"]) for x in r], np.concatenate([x["ops"] for x in r])
            base = [cagr(x["curva"]) for x in res[tn, "2xATR"]]
            gana = "-" if sn == "2xATR" else f"{sum(a > b for a, b in zip(g, base))} de {SEMILLAS}"
            out.append(f"| {tn} | {sn} | {es(np.median(g))} % | {es(min(g))} % / {es(max(g))} % | "
                       f"{es(np.median([caida(x['curva']) for x in r]))} % | {es(100 * np.mean([x['expo'] for x in r]), 0, False)} % | "
                       f"{len(ops) // SEMILLAS} | {es(100 * (ops > 0).mean(), 0, False)} % | {es(ops.mean(), 2)} % | {gana} |")
    out += ["", f"SPY comprado y mantenido: {es(cagr(sc, sc[0]))} % anual, caída máxima {es(caida(sc))} %.", "",
            "## Por año (mediana de las carteras)", ""]
    anos = sorted(set(dias.year))
    out += ["| Tamaño | Stop | " + " | ".join(map(str, anos)) + " |", "|---|---|" + "---|" * len(anos)]

    def por_ano(c):
        f = []
        for a in anos:
            ix = np.flatnonzero(dias.year == a)
            f.append(100 * (c[ix[-1]] / c[max(ix[0] - 1, 0)] - 1))
        return f
    for (tn, sn), r in res.items():
        out.append(f"| {tn} | {sn} | " + " | ".join(es(x) + " %" for x in np.median([por_ano(x["curva"]) for x in r], axis=0)) + " |")
    out.append("| SPY | - | " + " | ".join(es(x) + " %" for x in por_ano(sc)) + " |")
    out += ["", f"({anos[0]} y {anos[-1]} pueden estar incompletos.)", "",
            "## Qué pasó 10 sesiones después de cada salida (señal a señal, sin cartera)", "",
            "| Método | Salida | Casos | Resultado de la operación | Después: media | Después: mediana | Subió | Frente a SPY | Años en que batió a SPY |",
            "|---|---|---|---|---|---|---|---|---|"]
    t = tras_salida(m, sc, so)
    t["ano"] = dias.year.to_numpy()[t.dia]
    for (ag, mot), g in t.groupby(["agente", "motivo"]):
        y = g.groupby("ano").vs_spy.mean()
        out.append(f"| {'Surfista' if ag == 'A' else 'Contrarian'} | {mot} | {len(g)} | {es(g.op.mean(), 2)} % | "
                   f"{es(g.despues.mean(), 2)} % | {es(g.despues.median(), 2)} % | {es(100 * (g.despues > 0).mean(), 0, False)} % | "
                   f"{es(g.vs_spy.mean(), 2)} % | {(y > 0).sum()} de {len(y)} |")
    # referencia: un valor cualquiera de la lista en 10 sesiones cualesquiera
    C = m["close"]
    ref = 100 * (C[10:] / C[:-10] - 1) - 100 * (sc[10:] / sc[:-10] - 1)[:, None]
    out += ["", f"Referencia: un valor cualquiera de la lista batió a SPY en {es(np.nanmean(ref), 2)} % de media en 10 "
            "sesiones (efecto, en parte, de elegir la lista en 2026).", "",
            "Simulación con reglas fijas; no reproduce el criterio de los agentes ni es una recomendación de inversión."]
    texto = "\n".join(out) + "\n"
    print(texto)
    if salida:
        salida.mkdir(parents=True, exist_ok=True)
        (salida / "backtest.md").write_text(texto, encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
