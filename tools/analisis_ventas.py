"""¿Se vende demasiado pronto? Mira qué hizo cada valor 5 y 10 sesiones después de venderlo.

Uso: python tools/analisis_ventas.py [carpeta_salida]
Solo lee state/operaciones.csv y descarga precios de Yahoo: no toca el torneo.
Imprime el informe; si se indica una carpeta, guarda además informe.md y ventas.csv.

Convenciones:
- La venta se hace a la apertura del día D. "5 sesiones después" = cierre de la sesión D+5.
- Se usan precios ajustados por dividendos y splits, en USD (sin efecto del EURUSD).
- Una venta sin suficientes sesiones posteriores queda fuera de ese plazo, no cuenta como 0.
- Las salidas alternativas miran como mucho 10 sesiones tras la venta real. Se decide con el
  cierre y se vende a la apertura siguiente, como en el torneo. No incluyen comisiones.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from torneo.indicators import atr  # noqa: E402

PLAZOS = (5, 10)
MAX_SES = 10
INDICE = "^GSPC"
NOMBRES = {"A": "El Surfista", "B": "El Contrarian"}


def motivo(agente: str, kind: str, reason: str) -> str:
    if kind == "stop":
        return "Stop automático"
    if agente == "A":
        return "Decisión del agente"
    # El Contrarian solo menciona la SMA200 en una venta cuando el valor la ha perdido
    return "Pierde la SMA200" if "SMA200" in reason else "Objetivo (SMA20)"


def cargar_ventas(path: Path) -> list[dict]:
    """Empareja cada venta con su precio medio y fecha de compra."""
    ops = pd.read_csv(path, keep_default_na=False)
    ops = ops[ops.status == "EJECUTADA"]
    abiertas, ventas = {}, []
    for r in ops.itertuples():
        k, n, px = (r.agent, r.ticker), float(r.shares), float(r.price_local)
        if r.action == "BUY":
            p = abiertas.setdefault(k, {"n": 0.0, "coste": 0.0, "fecha": r.exec_date})
            p["n"] += n
            p["coste"] += n * px
            continue
        p = abiertas[k]
        medio = p["coste"] / p["n"]
        ventas.append({"agente": r.agent, "ticker": r.ticker, "compra": p["fecha"],
                       "venta": r.exec_date, "decidida": r.decided, "precio_compra": medio,
                       "precio_venta": px, "motivo": motivo(r.agent, r.kind, r.reason)})
        p["n"] -= n
        p["coste"] -= n * medio
        if p["n"] < 1e-6:
            del abiertas[k]
    return ventas


def descargar(tickers: list[str]) -> dict[str, pd.DataFrame]:
    import yfinance as yf

    raw = yf.download(tickers, period="1y", group_by="ticker", auto_adjust=True,
                      threads=True, progress=False)
    ny = pd.Timestamp.now(tz="America/New_York")
    out = {}
    for t in tickers:
        if t not in raw.columns.get_level_values(0):
            continue
        df = raw[t].dropna(subset=["Open", "High", "Low", "Close"]).copy()
        df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
        if ny.hour * 60 + ny.minute < 16 * 60 + 15:   # no usar la vela de hoy sin cerrar
            df = df[df.index < ny.tz_localize(None).normalize()]
        if len(df):
            out[t] = df
    return out


def _salida(df: pd.DataFrame, i0: int, desde: int, fin: int, stop_en) -> float:
    """Precio de salida: apertura siguiente al primer cierre bajo el stop, o cierre de `fin`."""
    for i in range(desde, fin):
        if df.Close.iloc[i] < stop_en(i):
            return float(df.Open.iloc[max(i + 1, i0)])
    return float(df.Close.iloc[fin])


def alternativa(v: dict, df: pd.DataFrame, i0: int) -> float | None:
    """% extra (sobre toda la posición) de la salida propuesta frente a la venta real."""
    fin = i0 + MAX_SES
    if fin >= len(df):
        return None
    px = float(df.Open.iloc[i0])
    compra = v["precio_compra"] * px / v["precio_venta"]   # pasa la compra a precios ajustados
    a = atr(df)
    if v["agente"] == "B" and v["motivo"] == "Objetivo (SMA20)":
        if px <= compra:      # ya está por debajo del precio de compra: se vende todo
            return 0.0

        def stop(i):
            return max(compra, df.Close.iloc[i0:i + 1].max() - 2 * a.iloc[i])
        return 50 * (_salida(df, i0, i0, fin, stop) / px - 1)
    if v["agente"] == "A" and v["motivo"] == "Stop automático":
        ini = df.index.searchsorted(pd.Timestamp(v["compra"]))

        def stop(i):
            pico = df.Close.iloc[ini:i + 1].max()
            return pico - (2 if pico >= 1.08 * compra else 3) * a.iloc[i]
        dec = df.index.get_loc(pd.Timestamp(v["decidida"]))
        # una decisión anterior a la venta se ejecuta, como la real, en la apertura de la venta
        return 100 * (_salida(df, i0, dec, fin, stop) / px - 1)
    return None


def analizar(ventas: list[dict], precios: dict[str, pd.DataFrame]) -> tuple[pd.DataFrame, list]:
    idx, filas, avisos = precios[INDICE], [], []
    for v in ventas:
        df, d = precios.get(v["ticker"]), pd.Timestamp(v["venta"])
        if df is None or d not in df.index or d not in idx.index:
            avisos.append(f"{v['ticker']} ({v['venta']}): sin precios, queda fuera")
            continue
        i0, j0 = df.index.get_loc(d), idx.index.get_loc(d)
        px = float(df.Open.iloc[i0])
        if abs(px / v["precio_venta"] - 1) > 0.03:
            avisos.append(f"{v['ticker']} ({v['venta']}): Yahoo da {px:.2f} y el torneo "
                          f"{v['precio_venta']:.2f} (dividendo, split o dato corregido)")
        f = {**v, "rent_venta": 100 * (v["precio_venta"] / v["precio_compra"] - 1)}
        for n in PLAZOS:
            ok = i0 + n < len(df) and j0 + n < len(idx)
            f[f"tras_{n}"] = 100 * (df.Close.iloc[i0 + n] / px - 1) if ok else None
            sp = 100 * (idx.Close.iloc[j0 + n] / idx.Open.iloc[j0] - 1) if ok else None
            f[f"vs_sp_{n}"] = f[f"tras_{n}"] - sp if ok else None
        f["alternativa"] = alternativa(v, df, i0)
        filas.append(f)
    t = pd.DataFrame(filas)
    num = [c for c in t if c.startswith(("tras_", "vs_sp_"))] + ["alternativa"]
    t[num] = t[num].astype(float)
    return t, avisos


def _p(x) -> str:
    return "-" if pd.isna(x) else f"{x:+.1f} %".replace(".", ",")


def informe(t: pd.DataFrame, avisos: list) -> str:
    out = ["# ¿Se vende demasiado pronto?", "",
           "Positivo tras la venta = el valor siguió subiendo (se vendió pronto).", ""]
    for n in PLAZOS:
        out += [f"## {n} sesiones después", "",
                "| Analista | Motivo | Ventas | Subió en | Media | Mediana | Media frente al S&P |",
                "|---|---|---|---|---|---|---|"]
        for (a, m), g in t.dropna(subset=[f"tras_{n}"]).groupby(["agente", "motivo"]):
            s = g[f"tras_{n}"]
            out.append(f"| {NOMBRES[a]} | {m} | {len(s)} | {(s > 0).sum()} | {_p(s.mean())} | "
                       f"{_p(s.median())} | {_p(g[f'vs_sp_{n}'].mean())} |")
        out += ["", f"Sin {n} sesiones posteriores todavía: {t[f'tras_{n}'].isna().sum()}.", ""]
    out += ["## Salidas alternativas (máximo 10 sesiones más)", "",
            "Contrarian: media posición al objetivo y el resto con stop. "
            "Surfista: stop de 3xATR, 2xATR si llegó a ganar un 8 %.", "",
            "| Analista | Ventas | Mejor | Igual | Peor | Diferencia media | Peor caso |",
            "|---|---|---|---|---|---|---|"]
    for a, g in t.dropna(subset=["alternativa"]).groupby("agente"):
        s = g.alternativa
        out.append(f"| {NOMBRES[a]} | {len(s)} | {(s > 1e-9).sum()} | {(s.abs() <= 1e-9).sum()} | "
                   f"{(s < -1e-9).sum()} | {_p(s.mean())} | {_p(s.min())} |")
    out += ["", "## Venta a venta", "",
            "| Analista | Valor | Venta | Motivo | Ganaba | +5 ses. | +10 ses. | Alternativa |",
            "|---|---|---|---|---|---|---|---|"]
    for r in t.itertuples():
        out.append(f"| {NOMBRES[r.agente]} | {r.ticker} | {r.venta} | {r.motivo} | "
                   f"{_p(r.rent_venta)} | {_p(r.tras_5)} | {_p(r.tras_10)} | {_p(r.alternativa)} |")
    if avisos:
        out += ["", "## Avisos", "", *[f"- {x}" for x in avisos]]
    out += ["", "Muestra pequeña y de un solo periodo de mercado: es una pista, no una prueba. "
            "Simulación sin dinero real; no es una recomendación de inversión."]
    return "\n".join(out) + "\n"


def main(salida: Path | None):
    ventas = cargar_ventas(ROOT / "state" / "operaciones.csv")
    precios = descargar(sorted({v["ticker"] for v in ventas}) + [INDICE])
    if INDICE not in precios:
        sys.exit("Yahoo no ha devuelto el S&P 500; vuelve a intentarlo en unos minutos.")
    t, avisos = analizar(ventas, precios)
    texto = informe(t, avisos)
    print(texto)
    if salida:
        salida.mkdir(parents=True, exist_ok=True)
        (salida / "informe.md").write_text(texto, encoding="utf-8")
        t.round(3).to_csv(salida / "ventas.csv", index=False)


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
