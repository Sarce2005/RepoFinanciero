"""Diario del torneo 2 en Markdown: todo lo que ha pasado, sesión a sesión. Solo lee el estado.

python -m torneo2.main diario --modo oficial docs2/diario.md

No cambia ninguna regla ni ningún fichero de estado. Además de contar lo que se ha hecho, avisa de
lo que no se ve a simple vista: sesiones de bolsa que no se jugaron, órdenes aceptadas que nunca se
ejecutaron ni se cancelaron y fallos de la API de Claude. No lleva la hora de generación, para que
volver a generarlo sin sesión nueva no cambie el fichero.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from . import config, panel

NOMBRE, METODO = panel.NOMBRE, panel.METODO
ANALISTAS = [i for i in NOMBRE if i not in ("SP500", "QQQ")]
TIPO = {"stop": "stop", "senal": "señal obligatoria", "criterio": "criterio de Claude", "normal": "",
        "ampliacion": "ampliación", "excepcion": "EXCEPCIÓN", "agente": "criterio de Claude"}
# Días laborables sin bolsa en Nueva York dentro de las fechas de los modos. Si un día no está aquí y
# no se jugó, el diario lo marca como sesión que falta (o un cierre extraordinario de la bolsa).
FESTIVOS_NYSE = {"2026-11-26", "2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15"}


def _bloques(lineas: list[str]) -> list[str]:
    """Separa los párrafos con una línea en blanco; los elementos de una misma lista van seguidos."""
    out: list[str] = []
    for x in lineas:
        item = x.startswith(("- ", "    - "))
        if out and not (item and out[-1].startswith(("- ", "    - "))):
            out.append("")
        out.append(x)
    return out


def _eur(x) -> str:
    return f"{x:,.0f} €".replace(",", ".")


def _eur_signo(x) -> str:
    return ("+" if x >= 0 else "-") + _eur(abs(x))


def _pct(x) -> str:
    return "n/d" if x is None or pd.isna(x) else f"{100 * x:+.2f} %".replace(".", ",")


def _txt(s) -> str:
    """Texto en una línea, seguro dentro de una tabla."""
    return " ".join(str(s or "").split()).replace("|", "/")


def _jsonl(f: Path) -> list[dict]:
    return [json.loads(x) for x in f.read_text(encoding="utf-8").splitlines() if x.strip()] if f.exists() else []


def _csv(f: Path) -> pd.DataFrame:
    return pd.read_csv(f, keep_default_na=False, dtype=str) if f.exists() else pd.DataFrame()


def sesiones_que_faltan(jugadas: list[str], ini: str) -> list[str]:
    if not jugadas:
        return []
    dias = pd.bdate_range(ini, max(jugadas)).strftime("%Y-%m-%d")
    return [d for d in dias if d not in FESTIVOS_NYSE and d not in set(jugadas)]


def ordenes_perdidas(estado: Path, ultima: str) -> list[dict]:
    """Compras que el árbitro aceptó y que no se ejecutaron, no se cancelaron y ya no esperan."""
    ops, cs = _csv(estado / "operaciones.csv"), json.loads((estado / "carteras.json").read_text())
    hechas = set(zip(ops.cartera, ops.ticker, ops.decidida)) if len(ops) else set()
    esperan = {(i, o["t"], o["dec"]) for i, c in cs.items() for o in c["pend"]}
    fuera = []
    for r in _jsonl(estado / "decisiones.jsonl"):
        for o in r["compras"]:
            for i, res in (o.get("resultado") or {}).items():
                k = (i, o["ticker"], r["fecha"])
                if res == "aceptada" and r["fecha"] < ultima and k not in hechas and k not in esperan:
                    fuera.append({"fecha": r["fecha"], "jugador": NOMBRE[i], "ticker": o["ticker"]})
    for k in "AB":
        f = estado / "clasicos" / f"cartera_{k}.json"
        if not f.exists():
            continue
        ops = _csv(estado / "clasicos" / "operaciones.csv")
        hechas = set(zip(ops.agent, ops.ticker, ops.decided)) if len(ops) else set()
        esperan = {(k, o["ticker"], o["created"]) for o in json.loads(f.read_text())["pending"]}
        for r in _jsonl(estado / "clasicos" / "decisiones.jsonl"):
            for o in r["aceptadas"] if r["agent"] == k else []:
                t = (k, o["ticker"], r["date"])
                if r["date"] < ultima and t not in hechas and t not in esperan:
                    fuera.append({"fecha": r["date"], "jugador": NOMBRE[f"{k}-clasico"], "ticker": o["ticker"]})
    return fuera


def _marcador(t: dict) -> list[str]:
    out = ["| Jugador | Valor | Rentabilidad | Hoy | Caída máxima | Puesto frente a sus monos | Invertido |", "|---|--:|--:|--:|--:|--:|--:|"]
    for r in sorted(t["resumen"], key=lambda r: -r["rentabilidad"]):
        puesto = f"{r['puesto_monos']}.º de {r['de']}" if "puesto_monos" in r else "-"
        inv = f"{100 * r['invertido']:.0f} %" if "invertido" in r else "-"
        out.append(f"| {r['jugador']} | {_eur(r['valor_eur'])} | {_pct(r['rentabilidad'])} | {_pct(r['dia'])} | "
                   f"{_pct(r['caida_maxima'])} | {puesto} | {inv} |")
    return out


def _ejecutado(d: str, ops: pd.DataFrame, clas: pd.DataFrame) -> list[str]:
    filas = []
    if len(ops):
        o = ops[(ops.fecha == d) & ~ops.cartera.str.startswith("mono")]
        filas += [{"acc": r.accion, "t": r.ticker, "tipo": r.tipo, "estado": r.estado, "quien": NOMBRE[r.cartera], "eur": r.importe_eur,
                   "res": r.resultado_eur, "motivo": r.motivo, "sencillo": r.en_sencillo, "regla": r.regla_rota, "dec": r.decidida}
                  for r in o.itertuples()]
    if len(clas):
        o = clas[clas.exec_date == d]
        filas += [{"acc": r.action, "t": r.ticker, "tipo": "stop" if r.kind == "stop" else "agente", "estado": r.status,
                   "quien": NOMBRE[f"{r.agent}-clasico"], "eur": r.value_eur, "res": r.pnl_eur if r.action == "SELL" else "",
                   "motivo": r.reason, "sencillo": r.en_sencillo, "regla": "", "dec": r.decided, "nota": r.note} for r in o.itertuples()]
    if not filas:
        return ["Nada ejecutado hoy."]
    grupos: dict[tuple, list[dict]] = {}
    for f in filas:
        grupos.setdefault((f["acc"] != "SELL", f["t"], f["tipo"], f["estado"], f["motivo"]), []).append(f)
    out = []
    for (_, t, tipo, estado, motivo), fs in grupos.items():
        f0 = fs[0]
        acc = "Vende" if f0["acc"] == "SELL" else "Compra"
        quien = []
        for f in fs:
            x = f"{f['quien']}"
            if estado == "EJECUTADA":
                x += f" ({_eur(float(f['eur'] or 0))}"
                if f["res"] not in ("", None):
                    x += f", resultado {_eur_signo(float(f['res']))}"
                x += ")"
            quien.append(x)
        cab = f"- **{acc} {t}**" + (f" · {TIPO.get(tipo, tipo)}" if TIPO.get(tipo, tipo) else "")
        if estado != "EJECUTADA":
            cab += f" · ⚠️ {estado} (decidida el {f0['dec']})" + (f": {_txt(f0.get('nota'))}" if f0.get("nota") else "")
        out.append(f"{cab} — {', '.join(quien)}")
        if motivo:
            out.append(f"    - Motivo: {_txt(motivo)}")
        if f0["sencillo"]:
            out.append(f"    - En sencillo: {_txt(f0['sencillo'])}")
        if f0["regla"]:
            out.append(f"    - Regla que se salta: {_txt(f0['regla'])}")
    return out


def _resultado(res: dict | None) -> str:
    if not res:
        return "no llegó a ninguna cartera"
    bien = [NOMBRE[i] for i, r in res.items() if r == "aceptada"]
    mal = [f"{NOMBRE[i]} ({r or 'sin respuesta'})" for i, r in res.items() if r != "aceptada"]
    return "; ".join(x for x in (("aceptada en " + ", ".join(bien)) if bien else "", ("frenada en " + ", ".join(mal)) if mal else "") if x)


def _decision(r: dict) -> list[str]:
    out = [f"#### {METODO[r['metodo']]}" + (f" (compra hoy como {METODO[r['semaforo']]})" if r["metodo"] == "N" else "")]
    if r["usage"].get("error"):
        out.append(f"> ⚠️ Claude no pudo decidir: {_txt(r['usage']['error'])[:200]}. Los stops, las señales obligatorias y los monos siguen.")
    out.append(f"**Cómo ve el mercado:** {_txt(r['lectura'])}")
    out.append(f"**Candidatos del día:** {len(r['candidatos'])}" + (f" ({', '.join(r['candidatos'])})" if r["candidatos"] else ""))
    if r["casi"]:
        out.append("**Casi candidatos:** " + "; ".join(f"{t} (le falta: {_txt(m)})" for t, m in r["casi"]))
    if r["compras"]:
        out.append("**Quiere comprar:**")
        for o in r["compras"]:
            tipo = " · EXCEPCIÓN" if o.get("tipo") == "excepcion" else ""
            res = f"anulada: {o['anulada']}" if o.get("anulada") else _resultado(o.get("resultado"))
            out.append(f"- **{o['ticker']}**{tipo} — {res}.")
            out.append(f"    - Motivo: {_txt(o.get('motivo'))}")
            if o.get("por_que_este"):
                out.append(f"    - Por qué este: {_txt(o['por_que_este'])}")
            if o.get("en_sencillo"):
                out.append(f"    - En sencillo: {_txt(o['en_sencillo'])}")
            if o.get("regla_rota"):
                out.append(f"    - Regla que se salta: {_txt(o['regla_rota'])}")
    if r["ventas"]:
        out.append("**Quiere vender por criterio propio:**")
        out += [f"- **{v['ticker']}** — {_txt(v.get('motivo'))}" + (f" *En sencillo:* {_txt(v['en_sencillo'])}" if v.get("en_sencillo") else "")
                for v in r["ventas"]]
    if r["excepciones"]:
        out.append("**Excepciones usadas:**")
        out += [f"- {x['accion'].capitalize()} **{x['ticker']}** saltándose «{_txt(x['regla_rota'])}»: {_txt(x['motivo'])}" for x in r["excepciones"]]
    if r["revision"]:
        out.append("**Revisión de lo que ya tiene:**")
        out += [f"- {'✅' if x.get('sigue_valido') else '❌'} **{x['ticker']}**: {_txt(x.get('comentario'))}" for x in r["revision"]]
    if r["descartes"]:
        out.append("**Descarta:**")
        out += [f"- **{x['ticker']}**: {_txt(x['motivo'])}" for x in r["descartes"]]
    return _bloques(out)


def _clasico(r: dict) -> list[str]:
    out = [f"#### {NOMBRE[r['agent'] + '-clasico']}"]
    if r.get("usage", {}).get("error"):
        out.append(f"> ⚠️ Claude no pudo decidir: {_txt(r['usage']['error'])[:200]}.")
    out.append(f"**Cómo ve el mercado:** {_txt(r.get('lectura'))}")
    if r.get("aceptadas"):
        out.append("**Decide para mañana:**")
        for o in r["aceptadas"]:
            peso = f" ({o['weight_pct']} %)" if o.get("weight_pct") else ""
            out.append(f"- **{'Vende' if o.get('action') == 'SELL' else 'Compra'} {o['ticker']}**{peso}: {_txt(o.get('reason'))}"
                       + (f" *En sencillo:* {_txt(o['en_sencillo'])}" if o.get("en_sencillo") else ""))
    if r.get("rechazadas"):
        out.append("**El árbitro rechaza:**")
        out += [f"- {o.get('action')} {o.get('ticker')}: {_txt(o.get('rechazo'))}" for o in r["rechazadas"]]
    if r.get("revision_cartera"):
        out.append("**Revisión de lo que ya tiene:**")
        out += [f"- {x.get('decision')} **{x['ticker']}**: {_txt(x.get('motivo'))}" for x in r["revision_cartera"]]
    if r.get("descartes"):
        out.append(f"**Descarta:** {_txt(r['descartes'])}")
    return _bloques(out)


def escribir(estado: Path, salida: Path, ini: str, fin: str) -> str:
    t = panel.tablas(estado)
    eq = pd.read_csv(estado / "equity.csv", dtype={"grupo": str})
    fechas = sorted(eq.fecha.unique())
    v = eq.pivot(index="fecha", columns="cartera", values="valor_eur")
    cap = panel.base.INITIAL_CAPITAL
    ops, clas = _csv(estado / "operaciones.csv"), _csv(estado / "clasicos" / "operaciones.csv")
    dec, dec_cl = _jsonl(estado / "decisiones.jsonl"), _jsonl(estado / "clasicos" / "decisiones.jsonl")
    ultima = fechas[-1]
    faltan = sesiones_que_faltan(fechas, ini)
    perdidas = ordenes_perdidas(estado, ultima)
    canceladas = [] if not len(ops) else [(r.ticker, r.fecha, NOMBRE[r.cartera])
                                          for r in ops[(ops.estado != "EJECUTADA") & ~ops.cartera.str.startswith("mono")].itertuples()]
    canceladas += [] if not len(clas) else [(r.ticker, r.exec_date, NOMBRE[f"{r.agent}-clasico"])
                                            for r in clas[clas.status != "EJECUTADA"].itertuples()]
    fallos = [(r["fecha"], METODO[r["metodo"]]) for r in dec if r["usage"].get("error")]
    fallos += [(r["date"], NOMBRE[r["agent"] + "-clasico"]) for r in dec_cl if r.get("usage", {}).get("error")]

    L = ["# Diario del torneo 2", "",
         "Todo lo que ha pasado en el torneo, con lo más reciente arriba. Lo genera el motor después de cada sesión "
         "a partir de `state2/`; no se edita a mano. Simulación sin dinero real: nada de esto es una recomendación de inversión.", "",
         f"**Última sesión jugada:** {ultima} · **Sesiones jugadas:** {len(fechas)} · **Torneo:** del {ini} al {fin}", "",
         "## Marcador", "", *_marcador(t), "",
         "El puesto frente a los monos compara al analista con carteras que compran al azar entre los mismos candidatos y con las mismas reglas.", "",
         "## Avisos", ""]
    L.append("- ✅ No falta ninguna sesión." if not faltan else
             f"- ⚠️ **Sesiones de bolsa sin jugar:** {', '.join(faltan)}. El motor recupera las que faltan si Yahoo tiene sus precios; "
             "si siguen aquí, no se jugaron (o la bolsa cerró de forma extraordinaria).")
    L.append("- ✅ Ninguna orden aceptada se ha perdido." if not perdidas else
             "- ⚠️ **Órdenes aceptadas que nunca se ejecutaron ni se cancelaron:** "
             + "; ".join(f"{p['jugador']} {p['ticker']} (decidida el {p['fecha']})" for p in perdidas) + ".")
    if canceladas:
        L.append(f"- ℹ️ **Órdenes canceladas** (sin precio durante {panel.base.PENDING_ORDER_MAX_AGE} sesiones o importe por debajo del mínimo): "
                 + "; ".join(f"{q} {t} el {f}" for t, f, q in canceladas) + ".")
    L.append("- ✅ Claude ha podido decidir en todas las sesiones." if not fallos else
             "- ⚠️ **Sesiones en que Claude no pudo decidir:** " + "; ".join(f"{f} ({q})" for f, q in fallos) + ".")
    L += ["", "## Órdenes para la próxima apertura", ""]
    if t["pendientes"]:
        L += ["| Jugador | Orden | Valor | Decidida | Tipo |", "|---|---|---|---|---|"]
        L += [f"| {p['jugador']} | {p['accion']} | {p['ticker']} | {p['decidida']} | {p['tipo']} |" for p in t["pendientes"]]
    else:
        L.append("Ninguna.")
    L += ["", "## Posiciones abiertas", ""]
    if t["posiciones"]:
        L += ["| Jugador | Valor | Comprado | Rentabilidad | Tipo |", "|---|---|---|--:|---|"]
        L += [f"| {p['jugador']} | {p['ticker']} | {p['comprado']} | {_pct(p['rentabilidad'])} | {p['tipo']} |"
              for p in sorted(t["posiciones"], key=lambda p: (p["jugador"], p["ticker"]))]
    else:
        L.append("Ninguna.")
    def sesion(i: int) -> list[str]:
        d = fechas[i]
        S = [f"### {d}", "", "| Jugador | Valor | Hoy | Desde el inicio |", "|---|--:|--:|--:|"]
        for j in NOMBRE:
            if j in v.columns and pd.notna(v.at[d, j]):
                hoy = v.at[d, j] / v[j].iloc[i - 1] - 1 if i else None
                S.append(f"| {NOMBRE[j]} | {_eur(v.at[d, j])} | {_pct(hoy)} | {_pct(v.at[d, j] / cap - 1)} |")
        S += ["", "**Ejecutado a la apertura**", "", *_ejecutado(d, ops, clas), ""]
        del_dia = [r for r in dec if r["fecha"] == d]
        if del_dia:
            S += ["**Decisiones para la sesión siguiente**", ""]
            luz = next((r for r in del_dia if r["metodo"] in "AB"), None)
            if luz:
                S += [f"El Semáforo sigue hoy al **{METODO[luz['semaforo']]}**: {_txt(luz['semaforo_motivo'])}.", ""]
            for r in sorted(del_dia, key=lambda r: "ABN".index(r["metodo"])):
                S += [*_decision(r), ""]
        for r in (r for r in dec_cl if r["date"] == d):
            S += [*_clasico(r), ""]
        if not del_dia and d == fin:
            S += ["Último día del torneo: solo se ejecutan las órdenes pendientes y se cierra el marcador.", ""]
        return S

    meses: dict[str, list[int]] = {}
    for i, d in enumerate(fechas):
        meses.setdefault(d[:7], []).append(i)
    carpeta = salida.parent / "sesiones"
    carpeta.mkdir(parents=True, exist_ok=True)
    for m, ix in meses.items():
        M = [f"# Torneo 2: sesiones de {m}", "", f"Lo más reciente arriba. [Volver al diario](../{salida.name})", ""]
        for i in reversed(ix):
            M += sesion(i)
        (carpeta / f"{m}.md").write_text("\n".join(M).rstrip() + "\n", encoding="utf-8")
    L += ["", "## Última sesión", "", *sesion(len(fechas) - 1), "## Todas las sesiones", ""]
    L += [f"- **{m}:** " + " · ".join(f"[{fechas[i][8:]}](sesiones/{m}.md#{fechas[i]})" for i in reversed(ix))
          for m, ix in reversed(meses.items())]
    texto = "\n".join(L).rstrip() + "\n"
    salida.parent.mkdir(parents=True, exist_ok=True)
    salida.write_text(texto, encoding="utf-8")
    return texto
