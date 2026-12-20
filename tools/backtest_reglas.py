"""Prueba con 5 años de precios de las reglas obligatorias del nuevo torneo, una a una y juntas.

Uso: python tools/backtest_reglas.py
Como en backtest_stops.py: elección al azar entre candidatos, 30 semillas, 12 posiciones,
riesgo del 0,65 %, sin API. Los sectores (tools/sectores.json) los escribió Claude de memoria.
"""
from __future__ import annotations

import json
import sys

import backtest_stops as b
import numpy as np
import pandas as pd
from torneo.indicators import adx, atr, macd, rsi, sma

RIESGO, POS, OPS, TOPE = 0.0065, 12, 5, 0.20
FINAL = "final" in sys.argv
METODOS = "metodos" in sys.argv


def preparar(precios, dias):
    col = {}
    for t, df in precios.items():
        c, h = df.Close, macd(df.Close)[2]
        a, ad = atr(df), adx(df)
        s20, s50, s200, sd = sma(c, 20), sma(c, 50), sma(c, 200), c.rolling(20).std()
        rup = c > df.High.rolling(20).max().shift()
        cruce = (h > 0) & (h.shift() <= 0)
        v = {"open": df.Open, "close": c, "atr": a, "s20": s20, "s50": s50, "s200": s200, "adx": ad,
             "adx5": ad.shift(5), "h": h, "neg3": (h < 0).rolling(3).sum() == 3, "rsi2": rsi(c, 2),
             "rsi14": rsi(c), "pb": (c - (s20 - 2 * sd)) / (4 * sd), "d1": c / c.shift() - 1,
             "d20": c / c.shift(20) - 1, "rup": rup, "cruce": cruce,
             "ev3": (rup | cruce).astype(float).rolling(3).max() > 0,
             "liq": (c * df.Volume).rolling(20).mean() >= b.MIN_TURNOVER_USD}
        for k, s in v.items():
            col.setdefault(k, {})[t] = s.astype(float).reindex(dias)
    return {k: pd.DataFrame(v).to_numpy(float) for k, v in col.items()}


def jugar(m, entra, score, met, sal, sectores, semilla, max_nuevas=OPS, max_sector=99, espera=0, parcial=None, ampliar=None, tope_sector=None):
    """`met` es "A", "B" o una lista con el método de compra de cada día ("" = no comprar); en ese
    caso entra, score, sal y max_sector son diccionarios por método y cada posición guarda el suyo."""
    if isinstance(met, str):
        entra, score, sal, max_sector = {met: entra}, {met: score}, {met: sal}, {met: max_sector}
        met = [met] * len(m["close"])
    rng = np.random.default_rng(semilla)
    O, C, A = m["open"], m["close"], m["atr"]
    caja = valor = 1.0
    pos, vender, comprar, vetado = {}, {}, [], {}
    curva, expo, ops, peor = [], [], [], 0.0
    for i in range(len(C)):
        pend = {}
        for j, fr in vender.items():
            if np.isnan(O[i, j]):
                pend[j] = fr
                continue
            p = pos[j]
            n = p["n"] * fr
            caja += n * O[i, j] * (1 - b.COM)
            p["gan"] += n * (O[i, j] * (1 - b.COM) - p["px"] * (1 + b.COM))
            p["n"] -= n
            if fr == 1:
                ops.append(100 * p["gan"] / p["coste"])
                peor = min(peor, 100 * p["gan"] / valor)
                del pos[j]
        for j, w, me in comprar:
            imp = min(w * valor, caja / (1 + b.COM))
            if np.isnan(O[i, j]) or imp < 0.02 * valor:
                continue
            if j in pos:              # ampliación: una sola vez, recalcula el precio medio
                p, n = pos[j], imp / O[i, j]
                caja -= imp * (1 + b.COM)
                p["px"] = (p["n"] * p["px"] + imp) / (p["n"] + n)
                p["n"] += n
                p["coste"] += imp
                p["amp"] = True
                continue
            if len(pos) >= POS:
                continue
            caja -= imp * (1 + b.COM)
            pos[j] = {"n": imp / O[i, j], "px": O[i, j], "pico": 0.0, "ult": O[i, j], "gan": 0.0,
                      "coste": imp, "parcial": False, "amp": False, "met": me}
        vender, comprar, inv = pend, [], 0.0
        for j, p in pos.items():
            c = C[i, j]
            if np.isnan(c):
                inv += p["n"] * p["ult"]
                continue
            p["ult"], p["pico"] = c, max(p["pico"], c)
            inv += p["n"] * c
            r = c / p["px"] - 1
            stop = c < p["pico"] - 2 * A[i, j] if p["met"] == "A" else r <= (0.0 if p["parcial"] else -0.08)
            if stop or sal[p["met"]][i, j]:
                vender[j] = 1
                if stop:
                    vetado[j] = i + espera
            elif parcial and not p["parcial"] and r >= parcial and j not in vender:
                vender[j], p["parcial"] = 0.5, True
        valor = caja + inv
        curva.append(valor)
        expo.append(inv / valor)
        salen = [j for j, f in vender.items() if f == 1]
        huecos = min(POS - len(pos) + len(salen), OPS - len(vender), max_nuevas)
        me = met[i]
        cand = np.flatnonzero(entra[me][i]) if me else np.array([], int)
        cand = cand[np.argsort(-np.nan_to_num(score[me][i, cand]) if me else cand, kind="stable")][:15]
        cand = [j for j in cand if j not in pos and vetado.get(j, -1) < i]
        if huecos > 0 and cand:
            cuenta = pd.Series([sectores[j] for j in pos if j not in salen]).value_counts().to_dict()
            for j in rng.permutation(cand):
                if huecos == 0:
                    break
                if cuenta.get(sectores[j], 0) >= max_sector[me]:
                    continue
                dist = 2 * A[i, j] / C[i, j] if me == "A" else 0.08
                w = min(RIESGO / dist, TOPE)
                if tope_sector:      # máx. 30 % de lo invertido por sector (suelo: como si hubiera un 50 % invertido)
                    peso = {q: p["n"] * p["ult"] / valor for q, p in pos.items() if q not in salen} | {q: x for q, x, _ in comprar}
                    en = sum(x for q, x in peso.items() if sectores[q] == sectores[j])
                    w = min(w, max(tope_sector * 0.5 - en, (tope_sector * sum(peso.values()) - en) / (1 - tope_sector)))
                    if w < 0.02:
                        continue
                cuenta[sectores[j]] = cuenta.get(sectores[j], 0) + 1
                comprar.append((int(j), w, me))
                huecos -= 1
        if ampliar is not None:
            libres = OPS - len(vender) - len(comprar)
            for j, p in pos.items():
                if libres > 0 and j not in vender and not p["amp"] and entra[p["met"]][i, j] and C[i, j] / p["px"] - 1 >= ampliar:
                    dist = 2 * A[i, j] / C[i, j] if p["met"] == "A" else 0.08
                    w = min(RIESGO / dist / 2, TOPE - p["n"] * C[i, j] / valor)
                    if w > 0:
                        comprar.append((int(j), w, p["met"]))
                        libres -= 1
    return np.array(curva), np.mean(expo), np.array(ops), peor


def main(precios=None):
    if precios is None:
        precios = b.descargar(pd.read_csv(b.ROOT / "torneo" / "lista_fija.csv")["ticker"].tolist() + ["SPY"]) if "nasdaq" not in sys.argv else b.descargar(
            pd.read_csv(b.ROOT / "tools" / "lista275.csv", keep_default_na=False)["ticker"].tolist() + ["SPY", "QQQ"])
    qqq = precios.pop("QQQ", None)
    spy = precios.pop("SPY")
    dias = spy.index[spy.index >= spy.index[-1] - pd.DateOffset(years=b.ANOS)]
    m = preparar(precios, dias)
    sec = json.loads((b.ROOT / "tools" / "sectores.json").read_text())
    sectores = [sec.get(t, t) for t in precios]
    sc = spy.Close.reindex(dias).to_numpy()
    mitad = len(dias) // 2
    an = lambda c, ini=1.0, n=None: 100 * ((c[-1] / ini) ** (252 / ((n or len(c)) - 1)) - 1)  # noqa: E731
    C, A, si = m["close"], m["atr"], np.ones_like(m["close"], bool)
    scA = m["adx"] + 100 * m["d20"] + 10 * m["rup"]
    scB = -m["rsi2"] - 20 * m["pb"]
    baseA = (C > m["s50"]) & (m["s50"] > m["s200"]) & (m["adx"] > 25) & ((m["rup"] == 1) | (m["h"] > 0)) & (m["liq"] == 1)
    baseB = (C > m["s200"]) & ((m["rsi2"] < 10) | (m["rsi14"] < 30) | (m["pb"] < 0)) & (m["liq"] == 1)
    x50 = C < m["s50"]
    hoy = (m["rup"] == 1) | (m["cruce"] == 1)
    ev3, salto, imp, adxs = m["ev3"] == 1, m["d1"] <= A / C, m["h"] >= 0.1 * A, m["adx"] > m["adx5"]
    xB = (C > m["s20"]) | (C < m["s200"]) | (m["rsi14"] > 70)
    r2 = m["rsi2"] < 10
    c12, c6, d2 = m["d20"] > -0.12, m["d1"] > -0.06, C > 1.02 * m["s200"]
    V = [
        ("A", "Base: reglas actuales", baseA, x50, {}),
        ("A", "Señal hoy (ruptura o cruce)", baseA & hoy, x50, {}),
        ("A", "Señal en 3 sesiones", baseA & ev3, x50, {}),
        ("A", "Sin comprar el día del salto (>1 ATR)", baseA & salto, x50, {}),
        ("A", "MACD mínimo 0,1 ATR", baseA & imp, x50, {}),
        ("A", "ADX subiendo", baseA & adxs, x50, {}),
        ("A", "Máx. 2 compras al día", baseA, x50, {"max_nuevas": 2}),
        ("A", "Máx. 3 por sector", baseA, x50, {"max_sector": 3}),
        ("A", "Salir: MACD negativo 1 día", baseA, x50 | (m["h"] < 0), {}),
        ("A", "Salir: MACD negativo 3 días", baseA, x50 | (m["neg3"] == 1), {}),
        ("A", "Salir: MACD negativo y bajo SMA20", baseA, x50 | ((m["h"] < 0) & (C < m["s20"])), {}),
        ("A", "Salir: ADX < 20", baseA, x50 | (m["adx"] < 20), {}),
        ("A", "Ampliar una vez si gana 5 %", baseA, x50, {"ampliar": 0.05}),
        ("A", "Ampliar una vez aunque pierda", baseA, x50, {"ampliar": -9}),
        ("A", "ENTRADAS juntas (3 ses., sin salto, MACD, 2/día, 3/sector)", baseA & ev3 & salto & imp, x50, {"max_nuevas": 2, "max_sector": 3}),
        ("A", "TODO + salir MACD y bajo SMA20", baseA & ev3 & salto & imp, x50 | ((m["h"] < 0) & (C < m["s20"])), {"max_nuevas": 2, "max_sector": 3}),
        ("A", "TODO + salir MACD 3 días", baseA & ev3 & salto & imp, x50 | (m["neg3"] == 1), {"max_nuevas": 2, "max_sector": 3}),
        ("A", "TODO + salir MACD y bajo SMA20 + ampliar ganadoras", baseA & ev3 & salto & imp, x50 | ((m["h"] < 0) & (C < m["s20"])), {"max_nuevas": 2, "max_sector": 3, "ampliar": 0.05}),
        ("B", "Base: reglas actuales", baseB, xB, {}),
        ("B", "RSI2 < 10 obligatorio", baseB & r2, xB, {}),
        ("B", "Caída 20 días menor del 12 %", baseB & c12, xB, {}),
        ("B", "Sin desplome del día (> -6 %)", baseB & c6, xB, {}),
        ("B", "2 % sobre la SMA200", baseB & d2, xB, {}),
        ("B", "Máx. 2 compras al día", baseB, xB, {"max_nuevas": 2}),
        ("B", "Máx. 2 por sector", baseB, xB, {"max_sector": 2}),
        ("B", "No recomprar 20 ses. tras stop", baseB, xB, {"espera": 20}),
        ("B", "Vender la mitad a +5 %", baseB, xB, {"parcial": 0.05}),
        ("B", "Ampliar una vez si no pierde", baseB, xB, {"ampliar": 0.0}),
        ("B", "Ampliar una vez aunque pierda", baseB, xB, {"ampliar": -9}),
        ("B", "ENTRADAS juntas", baseB & r2 & c12 & c6 & d2, xB, {"max_nuevas": 2, "max_sector": 2, "espera": 20}),
        ("B", "TODO + mitad a +5 %", baseB & r2 & c12 & c6 & d2, xB, {"max_nuevas": 2, "max_sector": 2, "espera": 20, "parcial": 0.05}),
    ]
    if FINAL:      # finalistas, con sorteos distintos a los de la primera ronda
        sal_m, sal_x = (m["h"] < 0) & (C < m["s20"]), m["adx"] < 20
        ent = baseA & ev3 & salto & imp
        lim = {"max_nuevas": 2, "max_sector": 3}
        sec2 = {"max_sector": 2}
        V = [
            ("A", "Base", baseA, x50, {}),
            ("A", "Base + salir MACD y bajo SMA20", baseA, x50 | sal_m, {}),
            ("A", "Base + salir ADX < 20", baseA, x50 | sal_x, {}),
            ("A", "Base + las dos salidas", baseA, x50 | sal_m | sal_x, {}),
            ("A", "Entradas obligatorias", ent, x50, lim),
            ("A", "Entradas obligatorias + salir MACD y bajo SMA20", ent, x50 | sal_m, lim),
            ("A", "Entradas obligatorias + salir ADX < 20", ent, x50 | sal_x, lim),
            ("A", "Entradas obligatorias + las dos salidas", ent, x50 | sal_m | sal_x, lim),
            ("A", "Solo sin salto y límites + las dos salidas", baseA & salto, x50 | sal_m | sal_x, lim),
            ("B", "Base", baseB, xB, {}),
            ("B", "2 % sobre SMA200 + 2 por sector", baseB & d2, xB, sec2),
            ("B", "RSI2 + 2 % sobre SMA200 + 2 por sector", baseB & r2 & d2, xB, sec2),
            ("B", "Lo anterior + 2 al día", baseB & r2 & d2, xB, {**sec2, "max_nuevas": 2}),
            ("B", "Lo anterior + caída 12 % y desplome 6 %", baseB & r2 & d2 & c12 & c6, xB, {**sec2, "max_nuevas": 2}),
        ]
    if "nasdaq" in sys.argv:
        return nasdaq(m, dias, spy, qqq, list(precios), sectores, an, {
            "entA": baseA & ev3 & salto & imp, "salA": x50 | (m["adx"] < 20), "scA": scA,
            "entB": baseB & r2 & d2, "salB": xB, "scB": scB})
    if METODOS:
        return comparar_metodos(m, dias, sc, spy, sectores, an, mitad, {
            "entA": baseA & ev3 & salto & imp, "salA": x50 | (m["adx"] < 20), "scA": scA,
            "entB": baseB & r2 & d2, "salB": xB, "scB": scB})
    print(f"R {dias[0].date()} {dias[-1].date()} valores {len(precios)} SPY {an(sc, sc[0]):.1f} caida {b.caida(sc):.1f} "
          f"mitad1 {an(sc[:mitad], sc[0]):.1f} mitad2 {an(sc[mitad:], sc[mitad - 1]):.1f}")
    print("R met | variante | anual | mitad1 | mitad2 | caida | invertido | ventas | ganadoras | media | peor op (pts cartera) | gana a base | candidatos/dia | dias sin cand")
    base = {}
    for met, nom, ent, sal, kw in V:
        ent = np.where(np.isnan(C), False, ent)
        rs = [jugar(m, ent, scA if met == "A" else scB, met, sal, sectores, s, **kw) for s in range(100 * FINAL, 100 * FINAL + b.SEMILLAS)]
        g = [an(r[0]) for r in rs]
        base.setdefault(met, g)
        o = np.concatenate([r[2] for r in rs])
        nc = ent.sum(1)
        print("R " + " | ".join([met, nom, f"{np.median(g):.1f}", f"{np.median([an(r[0][:mitad]) for r in rs]):.1f}",
              f"{np.median([an(r[0][mitad:], r[0][mitad - 1]) for r in rs]):.1f}", f"{np.median([b.caida(r[0]) for r in rs]):.1f}",
              f"{100 * np.mean([r[1] for r in rs]):.0f}", f"{len(o) // b.SEMILLAS}", f"{100 * (o > 0).mean():.0f}", f"{o.mean():.2f}",
              f"{np.median([r[3] for r in rs]):.2f}", f"{sum(x > y for x, y in zip(g, base[met]))}", f"{np.median(nc):.0f}", f"{100 * (nc == 0).mean():.0f}%"]))


def comparar_metodos(m, dias, sc, spy, sectores, an, mitad, x):
    """El Paciente y El Semáforo frente a los dos métodos nuevos. Reglas fijadas antes de probar."""
    C = m["close"]
    c = spy.Close
    s50, s200 = sma(c, 50).reindex(dias).to_numpy(), sma(c, 200).reindex(dias).to_numpy()
    sube, encima = (sc > s50) & (s50 > s200), sc > s200
    sem1 = ["A" if u else "B" if e else "" for u, e in zip(sube, encima)]
    sem2 = ["A" if u else "B" for u in sube]
    print(f"R dias: mercado al alza {100 * sube.mean():.0f}% | lateral {100 * (encima & ~sube).mean():.0f}% | bajo SMA200 {100 * (~encima).mean():.0f}%")
    entP = (C > m["s50"]) & (m["s50"] > m["s200"]) & (m["adx"] > 25) & (m["rsi2"] < 10) & (m["liq"] == 1)
    ent, sco, sal = ({"A": x[k + "A"], "B": x[k + "B"]} for k in ("ent", "sc", "sal"))
    lim, limB = {"max_nuevas": 2, "max_sector": 3}, {"max_nuevas": 2, "max_sector": 2, "espera": 20}
    mix = {"max_nuevas": 2, "max_sector": {"A": 3, "B": 2}, "espera": 20}
    V = [("Surfista nuevo", (x["entA"], x["scA"], "A", x["salA"]), lim),
         ("Contrarian nuevo", (x["entB"], x["scB"], "B", x["salB"]), limB),
         ("Paciente, sale como Surfista", (entP, -m["rsi2"], "A", x["salA"]), lim),
         ("Paciente, sale como Contrarian", (entP, -m["rsi2"], "B", x["salB"]), lim),
         ("Semáforo: bajo SMA200 no compra", (ent, sco, sem1, sal), mix),
         ("Semáforo: si no sube, Contrarian", (ent, sco, sem2, sal), mix)]
    print(f"R SPY {an(sc, sc[0]):.1f} caida {b.caida(sc):.1f} mitad1 {an(sc[:mitad], sc[0]):.1f} mitad2 {an(sc[mitad:], sc[mitad - 1]):.1f}")
    print("R variante | anual | min | max | mitad1 | mitad2 | caida | invertido | ventas | ganadoras | media op | candidatos/dia | sin candidatos | carteras > SPY")
    anos, guard = sorted(set(dias.year)), {}

    def fila(nom, cs, extra):
        g = [an(q) for q in cs]
        guard[nom] = g
        print("R " + " | ".join([nom, f"{np.median(g):.1f}", f"{min(g):.1f}", f"{max(g):.1f}",
              f"{np.median([an(q[:mitad]) for q in cs]):.1f}", f"{np.median([an(q[mitad:], q[mitad - 1]) for q in cs]):.1f}",
              f"{np.median([b.caida(q) for q in cs]):.1f}", *extra, f"{sum(v > an(sc, sc[0]) for v in g)}"]))
        ix = [np.flatnonzero(dias.year == a) for a in anos]
        print("R    por año " + " ".join(f"{a}:{np.median([100 * (q[k[-1]] / q[max(k[0] - 1, 0)] - 1) for q in cs]):+.1f}" for a, k in zip(anos, ix)))
    curvas = {}
    for nom, (e, sc_, me, sa), kw in V:
        limpia = {k: np.where(np.isnan(C), False, v) for k, v in e.items()} if isinstance(e, dict) else np.where(np.isnan(C), False, e)
        rs = [jugar(m, limpia, sc_, me, sa, sectores, s, **kw) for s in range(200, 200 + b.SEMILLAS)]
        curvas[nom] = [q[0] for q in rs]
        o = np.concatenate([q[2] for q in rs])
        nc = limpia.sum(1) if not isinstance(e, dict) else np.array([limpia[q][i].sum() if q else 0 for i, q in enumerate(me)])
        fila(nom, curvas[nom], [f"{100 * np.mean([q[1] for q in rs]):.0f}", f"{len(o) // b.SEMILLAS}", f"{100 * (o > 0).mean():.0f}",
             f"{o.mean():.2f}", f"{np.median(nc):.0f}", f"{100 * (nc == 0).mean():.0f}%"])
    fila("Mitad Surfista, mitad Contrarian", [(p + q) / 2 for p, q in zip(curvas["Surfista nuevo"], curvas["Contrarian nuevo"])], ["-"] * 6)
    for nom in guard:
        print(f"R {nom}: gana a Surfista nuevo {sum(p > q for p, q in zip(guard[nom], guard['Surfista nuevo']))} de {b.SEMILLAS}")


def nasdaq(m, dias, spy, qqq, tickers, sectores, an, x):
    """Tope del 30 % por sector y un Semáforo solo con valores del Nasdaq 100."""
    es = np.array([t in set(json.loads((b.ROOT / "tools" / "nasdaq100.json").read_text())) for t in tickers])
    nan = np.isnan(m["close"])
    fase = lambda d: ["A" if u else "B" for u in ((d.Close > sma(d.Close, 50)) & (sma(d.Close, 50) > sma(d.Close, 200))).reindex(dias)]  # noqa: E731
    fs, fq = fase(spy), fase(qqq)
    print(f"R al alza: SPY {100 * np.mean([q == 'A' for q in fs]):.0f}% QQQ {100 * np.mean([q == 'A' for q in fq]):.0f}% coinciden {100 * np.mean([p == q for p, q in zip(fs, fq)]):.0f}%")
    ent, sco, sal = ({"A": x[k + "A"], "B": x[k + "B"]} for k in ("ent", "sc", "sal"))
    todo = {k: v & ~nan for k, v in ent.items()}
    solo = {k: v & es for k, v in todo.items()}
    resto = {k: v & ~es for k, v in todo.items()}
    cnt, t30 = {"max_sector": {"A": 3, "B": 2}}, {"max_sector": {"A": 3, "B": 2}, "tope_sector": 0.30}
    V = [("Surfista 275", todo, ["A"] * len(dias), cnt), ("Surfista 275 + 30%", todo, ["A"] * len(dias), t30),
         ("Contrarian 275", todo, ["B"] * len(dias), cnt), ("Contrarian 275 + 30%", todo, ["B"] * len(dias), t30),
         ("Semáforo 275", todo, fs, cnt), ("Semáforo 275 + 30%", todo, fs, t30),
         ("Semáforo Nasdaq, fase QQQ", solo, fq, cnt), ("Semáforo Nasdaq, fase QQQ + 30%", solo, fq, t30),
         ("Semáforo Nasdaq, fase SPY + 30%", solo, fs, t30), ("Semáforo Nasdaq, fase QQQ, sin límite de sector", solo, fq, {"max_sector": {"A": 99, "B": 99}}),
         ("Semáforo sin Nasdaq + 30%", resto, fs, t30)]
    anos = sorted(set(dias.year))
    ix = [np.flatnonzero(dias.year == a) for a in anos]
    for n, d in (("SPY", spy), ("QQQ", qqq)):
        c = d.Close.reindex(dias).to_numpy()
        print(f"R {n} | {an(c, c[0]):.1f} | caida {b.caida(c):.1f} | " + " ".join(f"{a}:{100 * (c[k[-1]] / c[max(k[0] - 1, 0)] - 1):+.1f}" for a, k in zip(anos, ix)))
    print("R variante | anual | min | max | caida | invertido | sector max medio | ventas | candidatos/dia | sin cand | por año")
    for nom, e, f, kw in V:
        rs = [jugar(m, e, sco, f, sal, sectores, s, max_nuevas=2, espera=20, **kw) for s in range(300, 300 + b.SEMILLAS)]
        g = [an(q[0]) for q in rs]
        nc = np.array([e[k][i].sum() for i, k in enumerate(f)])
        print("R " + " | ".join([nom, f"{np.median(g):.1f}", f"{min(g):.1f}", f"{max(g):.1f}", f"{np.median([b.caida(q[0]) for q in rs]):.1f}",
              f"{100 * np.mean([q[1] for q in rs]):.0f}", "-", f"{np.mean([len(q[2]) for q in rs]):.0f}", f"{np.median(nc):.0f}", f"{100 * (nc == 0).mean():.0f}%",
              " ".join(f"{a}:{np.median([100 * (q[0][k[-1]] / q[0][max(k[0] - 1, 0)] - 1) for q in rs]):+.1f}" for a, k in zip(anos, ix))]))


if __name__ == "__main__":
    main()
