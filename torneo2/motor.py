"""Sesión diaria: ejecutar a la apertura -> valorar al cierre -> señales -> Claude y monos -> órdenes."""
from __future__ import annotations

import csv
import json
import logging
import zlib
from pathlib import Path

import numpy as np
import pandas as pd

from torneo import config as base
from torneo import engine as motor1
from torneo.portfolio import Portfolio
from torneo.strategies import STRATEGIES

from . import claude, config, senales

log = logging.getLogger(__name__)
COM = base.COMMISSION
_f = lambda d: pd.Timestamp(d).strftime("%Y-%m-%d")  # noqa: E731


# ------------------------------------------------------------------ carteras
def crear_carteras() -> dict:
    def c(i, grupo, met, mono):
        return {"id": i, "grupo": grupo, "met": met, "mono": mono, "cash": base.INITIAL_CAPITAL, "spy": 0.0,
                "relleno": 0.0, "pos": {}, "pend": [], "veto": {}, "valor": base.INITIAL_CAPITAL}
    out = {}
    for g in config.RIESGOS:
        for m in "AB":
            out[f"{m}-{g}"] = c(f"{m}-{g}", g, m, False)
    out["S-065"] = c("S-065", "semaforo", "S", False)
    out["N-065"] = c("N-065", "nasdaq", "N", False)
    for k in range(1, config.MONOS + 1):
        for g in ("clasico", *config.RIESGOS):
            for m in "AB":
                out[f"mono-{m}-{g}-{k:02d}"] = c(f"mono-{m}-{g}-{k:02d}", g, m, True)
        out[f"mono-S-065-{k:02d}"] = c(f"mono-S-065-{k:02d}", "semaforo", "S", True)
        out[f"mono-N-065-{k:02d}"] = c(f"mono-N-065-{k:02d}", "nasdaq", "N", True)
    return out


class Sesion:
    """Datos de un día, compartidos por todas las carteras."""

    def __init__(self, md, fecha, estado: Path, meta: dict, dry: bool):
        self.md, self.d, self.dir, self.meta, self.dry = md, fecha, estado, meta, dry
        _, self.ini, self.fin, self.fin_relleno = config.MODOS[meta["modo"]]
        self.fx = md.fx_on(fecha)
        self.spy = md.bar("SPY", fecha)
        self.n = len(md.prices["SPY"].loc[self.ini:fecha])      # número de sesión, para el veto
        self.relleno = _f(fecha) < self.fin_relleno
        self.filas: dict[str, list] = {"operaciones.csv": [], "equity.csv": []}

    def cierre(self, t, pos):
        return self.md.last_close(t, self.d) or pos["ult"]


def ajustar_splits(s: Sesion, c: dict):
    """Yahoo reescribe los precios pasados tras un split: se corrigen acciones y precios guardados."""
    for t, p in c["pos"].items():
        df = s.md.prices.get(t)
        if df is None or pd.Timestamp(p["ult_f"]) not in df.index:
            continue
        k = float(df.Close.loc[p["ult_f"]]) / p["ult"]
        if abs(k - 1) > 0.2:
            log.warning("%s: split o ajuste x%.3f en %s", c["id"], k, t)
            p["n"] /= k
            for q in ("px", "pico", "ult"):
                p[q] *= k


def _anota(s: Sesion, c: dict, o: dict, estado: str, n=0.0, px=0.0, eur=0.0, res=None):
    s.filas["operaciones.csv"].append({
        "fecha": _f(s.d), "decidida": o["dec"], "cartera": c["id"], "accion": o["acc"], "ticker": o["t"],
        "tipo": o["tipo"], "estado": estado, "acciones": round(n, 4), "precio_usd": round(px, 4),
        "importe_eur": round(eur, 2), "resultado_eur": "" if res is None else round(res, 2),
        "motivo": "" if c["mono"] else o.get("motivo", ""), "en_sencillo": "" if c["mono"] else o.get("sencillo", ""),
        "regla_rota": o.get("regla", "")})


def _spy(s: Sesion, c: dict, eur: float, px: float):
    """Compra (eur > 0) o vende (eur < 0) relleno. `eur` es lo que sale de la caja o entra en ella."""
    p = px / s.fx
    c["spy"] += eur / (1 + COM) / p if eur > 0 else eur / (1 - COM) / p
    c["cash"] -= eur
    c["relleno"] -= eur          # saldo del relleno: al sumar su valor da la ganancia


def ejecutar(s: Sesion, c: dict):
    quedan = []
    ap_spy = float(s.spy["Open"])
    if c["spy"] > 0 and not s.relleno:
        _spy(s, c, -c["spy"] * ap_spy / s.fx * (1 - COM), ap_spy)
        c["spy"] = 0.0
    for o in sorted(c["pend"], key=lambda o: o["acc"] != "SELL"):
        t, bar = o["t"], s.md.bar(o["t"], s.d)
        if bar is None:
            o["edad"] = o.get("edad", 0) + 1
            if o["edad"] > base.PENDING_ORDER_MAX_AGE:
                _anota(s, c, o, "CANCELADA")
            else:
                quedan.append(o)
            continue
        px = float(bar["Open"])
        eur = px / s.fx
        if o["acc"] == "SELL":
            p = c["pos"].pop(t)
            bruto = p["n"] * eur
            c["cash"] += bruto * (1 - COM)
            _anota(s, c, o, "EJECUTADA", p["n"], px, bruto, bruto * (1 - COM) - p["coste"])
            continue
        libre = c["cash"] + c["spy"] * ap_spy / s.fx * (1 - COM)
        imp = min(o["w"] * c["valor"], libre / (1 + COM))
        n = int(imp / eur)
        if n * eur < base.MIN_TRADE_EUR:
            _anota(s, c, o, "CANCELADA")
            continue
        imp = n * eur
        falta = imp * (1 + COM) - c["cash"]
        if falta > 0:
            _spy(s, c, -falta, ap_spy)
        c["cash"] -= imp * (1 + COM)
        if t in c["pos"]:
            p = c["pos"][t]
            p["px"] = (p["px"] * p["n"] + px * n) / (p["n"] + n)
            p["n"] += n
            p["coste"] += imp * (1 + COM)
            p["amp"] = True
        else:
            c["pos"][t] = {"n": n, "px": px, "coste": imp * (1 + COM), "pico": 0.0, "fecha": _f(s.d), "met": o["met"],
                           "amp": False, "motivo": o.get("motivo", ""), "tipo": o["tipo"], "ult": px, "ult_f": _f(s.d)}
        _anota(s, c, o, "EJECUTADA", n, px, imp)
    c["pend"] = quedan
    if s.relleno and c["grupo"] != "clasico" and c["spy"] > 0 and c["cash"] > 1:
        _spy(s, c, c["cash"], ap_spy)


def valorar(s: Sesion, c: dict):
    ci_spy, acc = float(s.spy["Close"]), 0.0
    for t, p in c["pos"].items():
        cl = s.cierre(t, p)
        if s.md.bar(t, s.d) is not None:
            p["ult"], p["ult_f"], p["pico"] = cl, _f(s.d), max(p["pico"], cl)
        acc += p["n"] * cl / s.fx
    if s.n == 1 and s.relleno and c["grupo"] != "clasico":
        _spy(s, c, c["cash"], ci_spy)
    vspy = c["spy"] * ci_spy / s.fx
    c["valor"] = c["cash"] + vspy + acc
    _equity(s, c["id"], c["grupo"], c["met"], c["mono"], c["valor"], c["cash"], acc, vspy, len(c["pos"]),
            c["relleno"] + vspy)


def _equity(s, i, grupo, met, mono, valor, cash, acc, vspy, n, relleno):
    s.filas["equity.csv"].append({
        "fecha": _f(s.d), "cartera": i, "grupo": grupo, "metodo": met, "mono": int(mono), "valor_eur": round(valor, 2),
        "caja_eur": round(cash, 2), "acciones_eur": round(acc, 2), "spy_eur": round(vspy, 2), "posiciones": n,
        "relleno_eur": round(relleno, 2)})


# ------------------------------------------------------------------ decisiones
def ampliable(p: dict, f: dict, t: str, cands: list) -> bool:
    return t in cands and not p["amp"] and f["close"] / p["px"] - 1 >= (0.05 if p["met"] == "A" else 0.0)


def ordenar(s: Sesion, c: dict, met: str, lista: list[dict], fichas, cands, casi, sectores, ventas=(), aguantar=()) -> dict:
    """Convierte una lista ordenada de compras en órdenes, aplicando el reglamento. Devuelve qué pasó con cada una."""
    clas = c["grupo"] == "clasico"
    hoy, res = _f(s.d), {}
    vend = {o["t"] for o in c["pend"] if o["acc"] == "SELL"}
    pedidas = []
    for t, p in c["pos"].items():
        if t in vend or t not in fichas:
            continue
        sal = senales.salida(p["met"], p, fichas[t], clas)
        if sal and not (sal[0] != "stop" and (p["met"], t) in aguantar):
            pedidas.append((sal[0] != "stop", {"acc": "SELL", "t": t, "tipo": sal[0], "motivo": sal[1]}))
        elif not sal and (v := next((v for m, v in ventas if v["ticker"] == t and m == p["met"]), None)):
            pedidas.append((2, {"acc": "SELL", "t": t, "tipo": "criterio", "motivo": v["motivo"], "sencillo": v["en_sencillo"]}))
    pedidas.sort(key=lambda x: x[0])
    for _, o in pedidas[:config.MAX_OPS]:
        c["pend"].append({**o, "dec": hoy})
        vend.add(o["t"])
        if o["tipo"] == "stop" and c["pos"][o["t"]]["met"] == "B":
            c["veto"][o["t"]] = s.n + config.VETO_STOP
    ops = sum(o["dec"] == hoy for o in c["pend"])
    esperan = {o["t"] for o in c["pend"] if o["acc"] == "BUY"}
    huecos = (config.POS_CLASICO if clas else config.POS_NUEVO) - len(set(c["pos"]) - vend) - len(esperan - set(c["pos"]))
    cuenta = pd.Series([sectores[t] for t in (set(c["pos"]) - vend) | esperan], dtype=object).value_counts().to_dict()
    nuevas = 0
    max_valores, tope = ((config.MAX_SECTOR_NASDAQ, config.TOPE_SECTOR_NASDAQ) if c["grupo"] == "nasdaq"
                         else (config.MAX_SECTOR, config.TOPE_SECTOR))
    peso = {t: p["n"] * p["ult"] / s.fx / c["valor"] for t, p in c["pos"].items() if t not in vend}
    for o in c["pend"]:
        if o["acc"] == "BUY":
            peso[o["t"]] = peso.get(o["t"], 0) + o["w"]
    for o in lista:
        t, tipo = o["ticker"], o["tipo"]
        f, p = fichas.get(t), c["pos"].get(t)
        porque = None
        if ops >= config.MAX_OPS:
            porque = "límite de 5 operaciones"
        elif t in esperan or t in vend or f is None:
            porque = "ya tiene una orden"
        elif tipo == "ampliacion" or p:
            if not p:
                porque = "no la tiene"
            elif tipo != "ampliacion" or not ampliable(p, f, t, cands):
                porque = "ya la tiene y no es ampliable"
        elif tipo == "excepcion" and t not in casi or tipo == "normal" and t not in cands:
            porque = "no cumple las señales"
        elif huecos <= 0:
            porque = "cartera llena"
        elif not clas:
            if nuevas >= config.MAX_NUEVAS_DIA:
                porque = "límite de 2 valores nuevos al día"
            elif cuenta.get(sectores[t], 0) >= max_valores:
                porque = f"máximo de {max_valores} valores por sector"
            elif met == "B" and c["veto"].get(t, 0) >= s.n:
                porque = "stop reciente"
        if porque:
            res[t] = porque
            continue
        if clas:
            w = config.PESO_MONO_CLASICO
        else:
            w = config.RIESGOS["065" if c["grupo"] in ("semaforo", "nasdaq") else c["grupo"]] / (2 * f["atr_pct"] / 100 if met == "A" else 0.08)
            w = min(w, config.TOPE) / (1 if tipo == "normal" else 2)
            if p:
                w = min(w, config.TOPE - p["n"] * p["ult"] / s.fx / c["valor"])
            # tope por sector: se recorta la compra hasta que quepa
            en, k = sum(x for q, x in peso.items() if sectores[q] == sectores[t]), tope
            w = min(w, max(k * config.SUELO_INVERTIDO - en, (k * sum(peso.values()) - en) / (1 - k)))
            if w * c["valor"] < base.MIN_TRADE_EUR * 1.05:
                res[t] = f"tope del {tope:.0%} por sector"
                continue
        res[t] = "aceptada"
        peso[t] = peso.get(t, 0) + w
        c["pend"].append({"acc": "BUY", "t": t, "w": w, "tipo": tipo, "met": met, "dec": hoy, "motivo": o.get("motivo", ""),
                          "sencillo": o.get("en_sencillo", ""), "regla": o.get("regla_rota", "") if tipo == "excepcion" else ""})
        ops += 1
        if not p:
            huecos, nuevas = huecos - 1, nuevas + 1
            cuenta[sectores[t]] = cuenta.get(sectores[t], 0) + 1
    return res


def preguntar(s: Sesion, quien: str, met: str, cs: dict, fichas, cands, casi, sectores, semaforo, nota="") -> dict:
    """Una llamada a Claude. `quien`: A, B o N (Semáforo Nasdaq, que decide aparte con el método del día)."""
    sem = pd.Timestamp(s.d).strftime("%G-W%V")
    libre = s.meta["excepciones"].get(quien) != sem
    cas = casi[:config.CASI] if libre else []
    usan = [cs["N-065"]] if quien == "N" else [cs[f"{met}-{g}"] for g in config.RIESGOS] + [cs["S-065"]]
    resumen = [{"cartera": c["id"], "valor_eur": round(c["valor"]), "posiciones": len(c["pos"]),
                "invertido_pct": round(100 * sum(p["n"] * p["ult"] / s.fx for p in c["pos"].values()) / c["valor"])}
               for c in usan if c["met"] != "S" or semaforo == met]
    union = {}
    for c in usan:
        for t, p in c["pos"].items():
            if (p["met"] != met and quien != "N") or t not in fichas:
                continue
            f, sal = fichas[t], senales.salida(p["met"], p, fichas[t])
            u = union.setdefault(t, {
                "ticker": t, "sector": sectores[t], "carteras": [], "metodo": "Surfista" if p["met"] == "A" else "Contrarian", "comprado": p["fecha"],
                "rent_pct": round(100 * (f["close"] / p["px"] - 1), 1), "motivo_de_compra": p["motivo"],
                "cierre": round(f["close"], 2), "sma20": round(f["sma20"], 2), "sma50": round(f["sma50"], 2),
                "rsi14": round(f["rsi14"], 1), "adx14": round(f["adx14"], 1),
                "salida_obligatoria": f"{sal[0]}: {sal[1]}" if sal else None, "ampliable": ampliable(p, f, t, cands)})
            u["carteras"].append(c["id"])
            if p["met"] == "A" and f["macd_hist"] < 0:
                u["aviso"] = "MACD negativo"
    nuevos = [t for t in cands if t not in union]
    valores, tope = ((config.MAX_SECTOR_NASDAQ, config.TOPE_SECTOR_NASDAQ) if quien == "N" else (config.MAX_SECTOR, config.TOPE_SECTOR))
    nota += f" Límite por sector: {valores} valores y el {tope:.0%} de lo invertido."
    ctx = claude.contexto(met, _f(s.d), resumen, list(union.values()), cands, cas, fichas, sectores, libre, nota)
    try:
        dec, uso = claude.decidir_reglas(met, nuevos, cas, libre) if s.dry else claude.decidir(met, ctx)
        dec = {k: (dec.get(k) or ([] if k != "lectura_mercado" else "")) for k in claude.TOOL["input_schema"]["properties"]}
    except Exception as e:  # noqa: BLE001 - sin Claude siguen los stops, las señales y los monos
        log.error("Claude no ha podido decidir (%s): %s", quien, e)
        dec = {k: [] for k in claude.TOOL["input_schema"]["properties"]}
        dec["lectura_mercado"] = f"(Hoy no ha decidido: fallo técnico, {type(e).__name__})"
        uso = {"error": str(e)[:300]}
    # excepción: una por semana y método; aguantar tiene prioridad
    stops = {t for t, u in union.items() if (u["salida_obligatoria"] or "").startswith("stop")}
    agu = [a for a in dec["aguantar"] if a["ticker"] in union and union[a["ticker"]]["salida_obligatoria"] and a["ticker"] not in stops]
    agu = agu[:1] if libre else []
    compras, vistos, exc = [], set(), bool(agu)
    for o in dec["compras"]:
        if o["ticker"] in vistos or (o["tipo"] == "excepcion" and (exc or not libre or not o.get("regla_rota"))):
            o["anulada"] = "repetida" if o["ticker"] in vistos else "excepción no disponible o sin explicar"
            continue
        vistos.add(o["ticker"])
        exc |= o["tipo"] == "excepcion"
        compras.append(o)
    return {"met": met, "dec": dec, "uso": uso, "compras": compras, "aguantar": agu, "semana": sem, "nuevos": nuevos,
            "cands": cands, "casi": cas, "union": union}


def seguimiento(s: Sesion, segs: list):
    """Qué hicieron lo comprado y lo descartado 5 y 10 sesiones después, desde la apertura siguiente."""
    spy = s.md.prices["SPY"]
    for g in segs:
        if g.get("r10") is not None or g["ticker"] not in s.md.prices:
            continue
        df = s.md.prices[g["ticker"]]
        i, j = df.index.searchsorted(pd.Timestamp(g["fecha"]), "right"), spy.index.searchsorted(pd.Timestamp(g["fecha"]), "right")
        for n in (5, 10):
            if g.get(f"r{n}") is None and i + n < len(df) and j + n < len(spy):
                g[f"r{n}"] = round(float(df.Close.iloc[i + n] / df.Open.iloc[i] - 1), 5)
                g[f"spy{n}"] = round(float(spy.Close.iloc[j + n] / spy.Open.iloc[j] - 1), 5)


# ------------------------------------------------------------------ sesión
def jugar(md, fecha, estado: Path, meta: dict, dry: bool):
    s = Sesion(md, fecha, estado, meta, dry)
    sectores = json.loads((config.DIR / "sectores.json").read_text())
    fcar, fseg = estado / "carteras.json", estado / "seguimiento.json"
    cs = json.loads(fcar.read_text()) if fcar.exists() else crear_carteras()
    segs = json.loads(fseg.read_text()) if fseg.exists() else []
    clas = {k: Portfolio(k, estado / "clasicos") for k in "AB"}
    clas["A"].dir.mkdir(parents=True, exist_ok=True)

    for c in cs.values():
        ajustar_splits(s, c)
        ejecutar(s, c)
        valorar(s, c)
    for k, p in clas.items():
        p.execute_pending(md, fecha)
        eq = p.mark_to_market(md, fecha)
        meta.setdefault("cierres", {}).update({t: md.last_close(t, fecha) for t in p.positions})
        _equity(s, f"{k}-clasico", "clasico", k, False, eq, p.s["cash"], eq - p.s["cash"], 0, len(p.positions), 0)
    idx = float(md.bench.loc[:fecha, "^GSPC"].iloc[-1]) / s.fx
    meta.setdefault("sp500_unidades", base.INITIAL_CAPITAL / idx)
    _equity(s, "SP500", "indice", "-", False, meta["sp500_unidades"] * idx, 0, meta["sp500_unidades"] * idx, 0, 1, 0)
    qqq = float(md.prices["QQQ"].Close.iloc[-1]) / s.fx
    meta.setdefault("qqq_unidades", base.INITIAL_CAPITAL / qqq)
    _equity(s, "QQQ", "indice", "-", False, meta["qqq_unidades"] * qqq, 0, meta["qqq_unidades"] * qqq, 0, 1, 0)
    seguimiento(s, segs)

    if _f(fecha) < s.fin:
        _decidir_todo(s, cs, clas, segs, sectores)
    else:
        for c in cs.values():
            c["pend"] = []
    for nombre, filas in s.filas.items():
        if filas:
            f = estado / nombre
            nuevo = not f.exists()
            with f.open("a", newline="", encoding="utf-8") as h:
                w = csv.DictWriter(h, fieldnames=list(filas[0]))
                if nuevo:
                    w.writeheader()
                w.writerows(filas)
    for p in clas.values():
        p.s["last_run"] = _f(fecha)
        p.save()
    meta["ultima"] = _f(fecha)
    fcar.write_text(json.dumps(cs, ensure_ascii=False, indent=0))
    fseg.write_text(json.dumps(segs, ensure_ascii=False, indent=0))
    (estado / "meta.json").write_text(json.dumps(meta, indent=1))
    log.info("%s sesión %s jugada", meta["modo"], _f(fecha))


def _decidir_todo(s: Sesion, cs, clas, segs, sectores):
    md, d = s.md, s.d
    fichas = {t: senales.ficha(df.loc[:d].dropna(subset=["Close"])) for t, df in md.prices.items()
              if t not in ("SPY", "QQQ") and md.bar(t, d) is not None}
    minimo = base.MIN_AVG_TURNOVER_EUR * s.fx
    luz, por_que = senales.semaforo(md.prices["SPY"])
    luz_n, por_que_n = senales.semaforo(md.prices["QQQ"], "QQQ")
    ndx = set(json.loads((config.DIR / "nasdaq100.json").read_text()))
    snaps = motor1._snapshots(md, d).drop(index=["SPY", "QQQ"], errors="ignore")
    # clásicos: exactamente el motor y las instrucciones del primer torneo
    for k, p in clas.items():
        motor1._decide(p, STRATEGIES[k], md, d, snaps, p.s["last_equity"], s.dry)
    listas = {m: senales.candidatos(m, fichas, minimo) for m in "AB"}
    # la lista del Nasdaq se filtra antes de quedarse con los 15 primeros
    listas_n = {m: senales.candidatos(m, {t: f for t, f in fichas.items() if t in ndx}, minimo) for m in "AB"}
    registro = []
    preg = {m: preguntar(s, m, m, cs, fichas, *listas[m], sectores, luz) for m in "AB"}
    preg["N"] = preguntar(s, "N", luz_n, cs, fichas, *listas_n[luz_n], sectores, None,
                          f"Esta cartera solo compra valores del Nasdaq 100. {por_que_n}.")
    ventas = [(m, v) for m in "AB" for v in preg[m]["dec"]["ventas"]]
    aguantar = {(m, a["ticker"]) for m in "AB" for a in preg[m]["aguantar"]}
    for i, c in cs.items():
        met = {"S": luz, "N": luz_n}.get(c["met"], c["met"])
        cands, casi = (listas_n if c["met"] == "N" else listas)[met]
        if c["mono"]:
            cl = [t for t in STRATEGIES[met].screen(snaps).index if t in fichas] if c["grupo"] == "clasico" else cands
            rng = np.random.default_rng([config.SEMILLA, zlib.crc32(i.encode()), pd.Timestamp(d).toordinal()])
            lista = [{"ticker": str(t), "tipo": "normal"} for t in rng.permutation([t for t in cl if t not in c["pos"]])]
            ordenar(s, c, met, lista, fichas, cl, [], sectores)
        else:
            q, ven, agu = preg[met], ventas, aguantar
            if c["met"] == "N":
                q = preg["N"]
                ven = [(m, v) for m in "AB" for v in q["dec"]["ventas"]]
                agu = {(m, a["ticker"]) for m in "AB" for a in q["aguantar"]}
            res = ordenar(s, c, met, q["compras"], fichas, cands, [t for t, _ in q["casi"]], sectores, ven, agu)
            for o in q["compras"]:
                o.setdefault("resultado", {})[i] = res.get(o["ticker"])
    for m, q in preg.items():
        hechas = [o for o in q["compras"] if "aceptada" in o.get("resultado", {}).values()]
        exc = [{"accion": "comprar", "ticker": o["ticker"], "regla_rota": o["regla_rota"], "motivo": o["motivo"]}
               for o in hechas if o["tipo"] == "excepcion"]
        exc += [{"accion": "aguantar", "ticker": a["ticker"], "regla_rota": q["union"][a["ticker"]]["salida_obligatoria"],
                 "motivo": a["motivo"]} for a in q["aguantar"]]
        if exc:
            s.meta["excepciones"][m] = q["semana"]
        # quiso comprarlo y lo frenó un límite en todas las carteras: no es un descarte de Claude
        frenadas = [o for o in q["compras"] if o not in hechas and o["ticker"] in q["nuevos"]]
        no = [t for t in q["nuevos"] if t not in {o["ticker"] for o in hechas + frenadas}]
        desc = [x for x in q["dec"]["descartes"] if x["ticker"] in no][:2]
        if not q["uso"].get("error"):
            desc += [{"ticker": t, "motivo": "(Claude no explicó este descarte)"} for t in no
                     if t not in {x["ticker"] for x in desc}][:2 - len(desc)]
        for o in hechas:
            segs.append({"fecha": _f(d), "metodo": m, "ticker": o["ticker"], "clase": "comprado" if o["tipo"] == "normal" else o["tipo"],
                         "motivo": o["motivo"], "por_que_este": o["por_que_este"]})
        for o in frenadas:
            por = ", ".join(sorted({r for r in o["resultado"].values() if r}))
            segs.append({"fecha": _f(d), "metodo": m, "ticker": o["ticker"], "clase": "bloqueado",
                         "motivo": f"Lo frenó: {por}. Claude lo quería porque: {o['motivo']}"})
        for x in desc:
            segs.append({"fecha": _f(d), "metodo": m, "ticker": x["ticker"], "clase": "descartado", "motivo": x["motivo"]})
        registro.append({"fecha": _f(d), "metodo": m, "semaforo": luz_n if m == "N" else luz,
                         "semaforo_motivo": por_que_n if m == "N" else por_que, "lectura": q["dec"]["lectura_mercado"],
                         "candidatos": q["cands"], "casi": q["casi"], "compras": q["dec"]["compras"], "ventas": q["dec"]["ventas"],
                         "excepciones": exc, "descartes": desc, "revision": q["dec"]["revision_cartera"], "usage": q["uso"]})
    with (s.dir / "decisiones.jsonl").open("a", encoding="utf-8") as h:
        for r in registro:
            h.write(json.dumps(r, ensure_ascii=False) + "\n")


def pendientes(md, modo: str, meta: dict) -> list:
    _, ini, fin, _ = config.MODOS[modo]
    ix = md.prices["SPY"].index
    return [d for d in ix if ini <= _f(d) <= fin and _f(d) > meta.get("ultima", "")]


def ejecutar_modo(md, modo: str, dry: bool, estado: Path | None = None) -> int:
    """Juega todas las sesiones cerradas que falten: si un día falló, se recupera sin ver el futuro."""
    estado = estado or config.MODOS[modo][0]
    estado.mkdir(parents=True, exist_ok=True)
    f = estado / "meta.json"
    meta = json.loads(f.read_text()) if f.exists() else {"modo": modo, "excepciones": {}}
    ds = pendientes(md, modo, meta)
    for d in ds:
        hay = np.mean([md.bar(t, d) is not None for t in md.meta.index])
        if hay < config.MIN_COBERTURA:
            raise RuntimeError(f"{_f(d)}: solo hay precios del {hay:.0%} de los valores; se reintentará")
        jugar(md.truncate(d), d, estado, meta, dry)
    return len(ds)
