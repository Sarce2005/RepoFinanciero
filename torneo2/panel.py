"""Convierte el estado en las tablas JSON que lee el panel. Solo lee."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from torneo import config as base

NOMBRE = {"A-clasico": "Surfista clásico", "B-clasico": "Contrarian clásico", "A-050": "Surfista 0,50", "B-050": "Contrarian 0,50",
          "A-065": "Surfista 0,65", "B-065": "Contrarian 0,65", "S-065": "El Semáforo", "N-065": "Semáforo Nasdaq", "SP500": "S&P 500", "QQQ": "Nasdaq 100 (QQQ)"}
METODO = {"A": "Surfista", "B": "Contrarian", "N": "Semáforo Nasdaq"}
SENAL = {"stop": "Stop", "senal": "Señal obligatoria", "criterio": "Criterio de Claude", "normal": "Compra",
         "ampliacion": "Ampliación", "excepcion": "EXCEPCIÓN", "agente": "Criterio de Claude"}


def tablas(estado: Path) -> dict[str, list[dict]]:
    eq = pd.read_csv(estado / "equity.csv", dtype={"grupo": str})
    cap, fechas = base.INITIAL_CAPITAL, sorted(eq.fecha.unique())
    v = eq.pivot(index="fecha", columns="cartera", values="valor_eur")
    sp = v["SP500"].pct_change().fillna(0)
    info = eq.drop_duplicates("cartera").set_index("cartera")
    ult = eq[eq.fecha == fechas[-1]].set_index("cartera")
    resumen, evol, monos = [], [], []
    for i, nom in NOMBRE.items():
        s = v[i]
        fila = {"id": i, "jugador": nom, "valor_eur": round(s.iloc[-1], 2), "rentabilidad": round(s.iloc[-1] / cap - 1, 5),
                "caida_maxima": round(float((s / s.cummax().clip(lower=cap) - 1).min()), 5),
                "dia": round(float(s.iloc[-1] / s.iloc[-2] - 1), 5) if len(s) > 1 else 0.0}
        if i not in ("SP500", "QQQ"):
            e = eq[eq.cartera == i].set_index("fecha")
            expo = (e.acciones_eur + e.spy_eur) / e.valor_eur
            g = info[(info.mono == 1) & (info.grupo == info.grupo[i]) & (info.metodo == info.metodo[i])].index
            m = v[g].iloc[-1]
            fila |= {"puesto_monos": int((m > s.iloc[-1]).sum()) + 1, "de": len(g) + 1, "mono_mediano": round(m.median() / cap - 1, 5),
                     "invertido": round(ult.acciones_eur[i] / s.iloc[-1], 4), "posiciones": int(ult.posiciones[i]),
                     "relleno_eur": float(ult.relleno_eur[i]), "relleno_activo": bool(ult.spy_eur[i] > 0),
                     "sp500_misma_exposicion": round(float((1 + sp * expo.shift().fillna(0)).prod() - 1), 5)}
            monos += [{"grupo": nom, "tipo": "Mono", "rentabilidad": round(x / cap - 1, 5)} for x in m]
            monos.append({"grupo": nom, "tipo": "Analista", "rentabilidad": fila["rentabilidad"]})
        resumen.append(fila)
        evol += [{"fecha": f, "jugador": nom, "rentabilidad": round(x / cap - 1, 5)} for f, x in s.items()]

    cierres = json.loads((estado / "meta.json").read_text()).get("cierres", {})
    cs = json.loads((estado / "carteras.json").read_text())
    pos, pend = [], []
    for i, c in cs.items():
        if c["mono"]:
            continue
        for t, p in c["pos"].items():
            pos.append({"jugador": NOMBRE[i], "ticker": t, "comprado": p["fecha"], "rentabilidad": round(p["ult"] / p["px"] - 1, 5),
                        "tipo": SENAL[p["tipo"]], "motivo": p["motivo"]})
        pend += [{"jugador": NOMBRE[i], "accion": "Venta" if o["acc"] == "SELL" else "Compra", "ticker": o["t"], "decidida": o["dec"],
                  "tipo": SENAL[o["tipo"]], "motivo": o.get("motivo", "")} for o in c["pend"]]
    ops = []
    f = estado / "operaciones.csv"
    if f.exists():
        o = pd.read_csv(f, keep_default_na=False)
        o = o[~o.cartera.str.startswith("mono") & (o.estado == "EJECUTADA")]
        ops = [{"fecha": r.fecha, "jugador": NOMBRE[r.cartera], "accion": "Venta" if r.accion == "SELL" else "Compra", "ticker": r.ticker,
                "importe_eur": float(r.importe_eur), "resultado_eur": float(r.resultado_eur) if r.resultado_eur != "" else None,
                "tipo": SENAL[r.tipo], "motivo": r.motivo, "regla_rota": r.regla_rota} for r in o.itertuples()]
    for k in "AB":      # clásicos: formato del primer torneo
        i = f"{k}-clasico"
        c = json.loads((estado / "clasicos" / f"cartera_{k}.json").read_text())
        pos += [{"jugador": NOMBRE[i], "ticker": t, "comprado": p["entry_date"], "tipo": "Compra",
                 "rentabilidad": round(cierres[t] / p["entry_price"] - 1, 5) if cierres.get(t) else None,
                 "motivo": p.get("reason", "")} for t, p in c["positions"].items()]
        pend += [{"jugador": NOMBRE[i], "accion": "Venta" if o["action"] == "SELL" else "Compra", "ticker": o["ticker"],
                  "decidida": o["created"], "tipo": "Stop" if o.get("kind") == "stop" else "Criterio de Claude",
                  "motivo": o.get("reason", "")} for o in c["pending"]]
    f = estado / "clasicos" / "operaciones.csv"
    if f.exists():
        o = pd.read_csv(f, keep_default_na=False)
        ops += [{"fecha": r.exec_date, "jugador": NOMBRE[f"{r.agent}-clasico"], "accion": "Venta" if r.action == "SELL" else "Compra",
                 "ticker": r.ticker, "importe_eur": float(r.value_eur or 0), "resultado_eur": float(r.pnl_eur or 0) if r.action == "SELL" else None,
                 "tipo": "Stop" if r.kind == "stop" else "Criterio de Claude", "motivo": r.reason, "regla_rota": ""}
                for r in o[o.status == "EJECUTADA"].itertuples()]
    ops.sort(key=lambda r: r["fecha"], reverse=True)

    segs = json.loads((estado / "seguimiento.json").read_text())
    seg = [{"fecha": g["fecha"], "metodo": METODO[g["metodo"]], "ticker": g["ticker"],
            "clase": {"comprado": "Comprado", "descartado": "Descartado", "bloqueado": "Bloqueado", "ampliacion": "Ampliado", "excepcion": "Excepción"}[g["clase"]],
            "r5": g.get("r5"), "r10": g.get("r10"), "spy5": g.get("spy5"), "spy10": g.get("spy10"),
            "motivo": g["motivo"], "por_que_este": g.get("por_que_este", "")} for g in reversed(segs)]
    t, acierto = pd.DataFrame(seg), []
    if len(t):
        for (m, c), g in t.groupby(["metodo", "clase"]):
            acierto.append({"metodo": m, "clase": c, "casos": len(g),
                            **{k: None if g[k].isna().all() else round(float(g[k].astype(float).mean()), 5) for k in ("r5", "r10")},
                            "con_5": int(g.r5.notna().sum()), "con_10": int(g.r10.notna().sum())})
    dec, exc = [], []
    f = estado / "decisiones.jsonl"
    for r in map(json.loads, f.read_text().splitlines()) if f.exists() else []:
        hechas = [o for o in r["compras"] if "aceptada" in (o.get("resultado") or {}).values()]
        dec.append({"fecha": r["fecha"], "metodo": METODO[r["metodo"]], "semaforo": METODO[r["semaforo"]], "semaforo_motivo": r["semaforo_motivo"],
                    "lectura": r["lectura"], "candidatos": len(r["candidatos"]), "compras": ", ".join(o["ticker"] for o in hechas) or "-",
                    "ventas_por_criterio": ", ".join(o["ticker"] for o in r["ventas"]) or "-", "descartes": ", ".join(x["ticker"] for x in r["descartes"]) or "-",
                    "motivos_que_ya_no_valen": ", ".join(x["ticker"] for x in r["revision"] if not x["sigue_valido"]) or "-",
                    "fallo_api": r["usage"].get("error", "")})
        exc += [{"fecha": r["fecha"], "metodo": METODO[r["metodo"]], **x} for x in r["excepciones"]]
    dec.reverse()
    meta = json.loads((estado / "meta.json").read_text())
    tab = {"estado": [{"modo": meta["modo"], "ultima": fechas[-1], "sesiones": len(fechas),
                       "fallo_api": next((d["fallo_api"] for d in dec if d["fecha"] == dec[0]["fecha"] and d["fallo_api"]), "")}]}
    for filas, clave in ((pos, ("jugador", "ticker")), (pend, ("jugador", "ticker", "accion")), (ops, ("fecha", "jugador", "ticker", "accion")),
                         (seg, ("fecha", "metodo", "ticker", "clase")), (acierto, ("metodo", "clase")), (dec, ("fecha", "metodo"))):
        for r in filas:
            r["id"] = " ".join(r[k] for k in clave)
    return tab | {"resumen": resumen, "evolucion": evol, "monos": monos, "posiciones": pos, "pendientes": pend, "operaciones": ops,
            "seguimiento": seg, "acierto": acierto, "decisiones": dec, "excepciones": exc[::-1]}


def exportar(estado: Path, salida: Path):
    salida.mkdir(parents=True, exist_ok=True)
    for k, filas in tablas(estado).items():
        (salida / f"{k}.json").write_text(json.dumps(filas, ensure_ascii=False, indent=0), encoding="utf-8")
        print(f"{k}: {len(filas)} filas")
