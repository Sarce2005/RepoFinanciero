"""Ensayo completo con mercado sintético: python -m tests.test_torneo2"""
import json
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from torneo import data
from torneo2 import claude, config, diario, motor, panel, senales

sec = json.loads((config.DIR / "sectores.json").read_text())


def mercado(dias=300):
    md = data.synthetic(n_us=160, n_eu=0, days=dias, seed=3)
    nom = [t for t in pd.read_csv(config.DIR / "lista.csv", keep_default_na=False).ticker][:158] + ["SPY", "QQQ"]
    precios = {n: df.assign(Volume=df.Volume * 20) for n, df in zip(nom, md.prices.values())}
    return data.MarketData(precios, md.fx, md.bench, pd.DataFrame({"ticker": nom, "market": "US", "ccy": "USD"}))


def juega(md, dias, dry=True):
    ix = md.prices["SPY"].index[-dias:]
    f = [str(d.date()) for d in ix]
    d = Path(tempfile.mkdtemp())
    config.MODOS["t"] = (d, f[0], f[-1], f[9])
    motor.ejecutar_modo(md, "t", dry, d)
    return d, f


def main():
    md = mercado()
    d, f = juega(md, 25)
    eq = pd.read_csv(d / "equity.csv", dtype={"grupo": str})
    assert len(eq) == 25 * 90, len(eq)                       # 6 nuevas + 2 clásicas + 80 monos + 2 índices
    ops = pd.read_csv(d / "operaciones.csv", keep_default_na=False)
    cs = json.loads((d / "carteras.json").read_text())
    # contabilidad: la caja final sale de sumar flujos; el valor, de caja + acciones + SPY
    for i, c in cs.items():
        o = ops[(ops.cartera == i) & (ops.estado == "EJECUTADA")]
        b, v = o[o.accion == "BUY"].importe_eur.sum(), o[o.accion == "SELL"].importe_eur.sum()
        assert abs(100_000 - b * 1.001 + v * 0.999 + c["relleno"] - c["cash"]) < 1, i
        assert c["cash"] > -0.01 and c["spy"] == 0
    u = eq[~eq.grupo.isin(["indice"])]
    assert (abs(u.caja_eur + u.acciones_eur + u.spy_eur - u.valor_eur) < 0.05).all()
    nuevos = u[(u.grupo != "clasico")]
    assert (nuevos[nuevos.fecha < f[9]].caja_eur < 2).all() and (nuevos[nuevos.fecha >= f[9]].spy_eur == 0).all()
    assert (u[u.grupo == "clasico"].spy_eur == 0).all()
    assert nuevos.posiciones.max() <= 12 and u[u.grupo == "clasico"].posiciones.max() <= 10
    n = ops[(ops.accion == "BUY") & ~ops.cartera.str.contains("clasico")].groupby(["cartera", "decidida"]).size()
    assert n.max() <= 2
    assert ops.groupby(["cartera", "decidida"]).size().max() <= 5
    ndx = set(json.loads((config.DIR / "nasdaq100.json").read_text()))
    assert set(ops[ops.cartera.str.contains("N-065")].ticker) <= ndx
    for i, c in cs.items():      # tope por sector al final, con margen por lo que se haya movido el precio
        if c["grupo"] != "clasico":
            w = pd.Series({t: p["n"] * p["ult"] for t, p in c["pos"].items()}, dtype=float) / md.fx.iloc[-1] / c["valor"]
            if len(w):
                k, n = (0.50, 5) if c["grupo"] == "nasdaq" else (0.30, 3)
                g = w.groupby(lambda t: sec[t])
                assert g.sum().max() <= max(k / 2, k * w.sum()) + 0.08 and g.size().max() <= n, (i, w)
    # sin ver el futuro: jugar hasta la sesión 15 da lo mismo que las 15 primeras de 25
    d2 = Path(tempfile.mkdtemp())
    motor.ejecutar_modo(md.truncate(f[14]), "t", True, d2)
    e2 = pd.read_csv(d2 / "equity.csv", dtype={"grupo": str})
    pd.testing.assert_frame_equal(e2, eq[eq.fecha <= f[14]].reset_index(drop=True))
    # repetir no duplica; continuar desde el estado guardado da lo mismo que jugar seguido
    assert motor.ejecutar_modo(md.truncate(f[14]), "t", True, d2) == 0
    motor.ejecutar_modo(md, "t", True, d2)
    pd.testing.assert_frame_equal(pd.read_csv(d2 / "equity.csv", dtype={"grupo": str}), eq)
    # seguimiento a 5 y 10 sesiones
    g = next(x for x in json.loads((d / "seguimiento.json").read_text()) if x.get("r10") is not None)
    df = md.prices[g["ticker"]]
    k = df.index.get_loc(pd.Timestamp(g["fecha"])) + 1
    assert abs(g["r5"] - (df.Close.iloc[k + 5] / df.Open.iloc[k] - 1)) < 1e-4
    # señales: las salidas en el orden correcto y los límites de "casi"
    base = dict(close=100.0, sma20=95.0, sma50=90.0, sma200=80.0, adx14=30.0, atr=2.0, rsi14=50.0)
    assert senales.salida("A", {"pico": 110, "px": 100}, base)[0] == "stop"
    assert senales.salida("A", {"pico": 101, "px": 100}, {**base, "adx14": 19})[0] == "senal"
    assert senales.salida("A", {"pico": 101, "px": 100}, {**base, "adx14": 19}, clasico=True) is None
    assert senales.salida("B", {"px": 110, "pico": 0}, base)[0] == "stop"
    # Claude simulado que intenta saltarse las reglas
    usados = {"n": 0}

    def tramposo(met, ctx):
        tabla = ctx.split("CANDIDATOS QUE CUMPLEN")[1].split("EXCEPCIÓN DISPONIBLE")
        c = [x.split(",")[0] for x in tabla[0].splitlines()[2:] if "," in x]
        casi = [x.split(",")[0] for x in tabla[1].splitlines() if x.count(",") > 10 and not x.startswith("ticker")]
        usados["n"] += 1
        def o(t, tipo, **k): return {"ticker": t, "tipo": tipo, "motivo": "m", "por_que_este": "p", "en_sencillo": "e", **k}
        pos = [x["ticker"] for x in json.loads(ctx.split("(unión de las carteras)\n")[1].split("\n\nCANDIDATOS")[0])] if "(ninguna)" not in ctx else []
        return {"lectura_mercado": "x", "ventas": [], "revision_cartera": [], "descartes": [{"ticker": "NOEXISTE", "motivo": "z"}],
                "compras": [o("NOEXISTE", "normal")] + [o(t, "excepcion", regla_rota="r") for t in casi] + [o(t, "normal") for t in c],
                "aguantar": [{"ticker": t, "motivo": "m", "en_sencillo": "e"} for t in pos]}, {"input_tokens": 1}
    real, claude.decidir = claude.decidir, tramposo
    import torneo.engine as e1
    e1.decide_llm = lambda s, c: ({"ordenes": [], "lectura_mercado": "", "revision_cartera": [], "descartes": ""}, {})
    d3, _ = juega(md, 25, dry=False)
    dec = [json.loads(x) for x in (d3 / "decisiones.jsonl").read_text().splitlines()]
    sem = pd.Series([(r["metodo"], pd.Timestamp(r["fecha"]).strftime("%G-%V")) for r in dec for _ in r["excepciones"]])
    assert usados["n"] == 72 and len(sem) and sem.value_counts().max() == 1
    o3 = pd.read_csv(d3 / "operaciones.csv", keep_default_na=False)
    assert "NOEXISTE" not in set(o3.ticker)
    r3 = o3[~o3.cartera.str.startswith("mono") & (o3.accion == "BUY") & (o3.estado == "EJECUTADA")]
    assert r3.groupby(["cartera", "decidida"]).size().max() <= 2

    def sin_saldo(met, ctx): raise RuntimeError("Your credit balance is too low")
    claude.decidir = sin_saldo
    d4, _ = juega(md, 25, dry=False)
    claude.decidir = real
    assert all("credit" in json.loads(x)["usage"]["error"] for x in (d4 / "decisiones.jsonl").read_text().splitlines())
    t = panel.tablas(d)
    assert len(t["resumen"]) == 10 and len(t["monos"]) == 88 and t["acierto"]
    panel.tablas(d3), panel.tablas(d4)
    # diario: igual al repetirlo, y avisa de sesiones que faltan, órdenes perdidas y fallos de la API
    sal = Path(tempfile.mkdtemp()) / "docs2" / "diario.md"
    txt = diario.escribir(d, sal, f[0], f[-1])
    assert "## Marcador" in txt and "Ninguna orden aceptada se ha perdido" in txt, txt[:2000]
    assert sorted(p.name for p in (sal.parent / "sesiones").iterdir()) == sorted({x[:7] + ".md" for x in f})
    assert diario.escribir(d, sal, f[0], f[-1]) == txt
    assert diario.sesiones_que_faltan(["2026-12-28", "2026-12-31", "2027-01-04"], "2026-12-28") == ["2026-12-29", "2026-12-30"]
    o = pd.read_csv(d / "operaciones.csv", keep_default_na=False)
    vieja = next(x for x in o.itertuples() if x.accion == "BUY" and not x.cartera.startswith("mono") and x.decidida < f[-2])
    o.drop(index=vieja.Index).to_csv(d / "operaciones.csv", index=False)
    assert any(p["ticker"] == vieja.ticker for p in diario.ordenes_perdidas(d, f[-1]))
    assert "no pudo decidir" in diario.escribir(d4, sal, f[0], f[-1])
    print("OK", {k: len(v) for k, v in t.items()}, "excepciones", len(sem))
    print(pd.DataFrame(t["resumen"]).to_string())
    print(pd.DataFrame(t["acierto"]).to_string())


if __name__ == "__main__":
    sys.exit(main())
