"""Claude decide una vez al día por método; las carteras 0,50, 0,65 y El Semáforo ejecutan su lista."""
from __future__ import annotations

import json

from torneo import config as base
from torneo.strategies import STRATEGIES

from . import config

_T, _S = {"type": "string"}, {"type": "string", "description": "La misma idea sin jerga, 1-2 frases."}


def _lista(desc, props, req):
    return {"type": "array", "description": desc,
            "items": {"type": "object", "properties": props, "required": req}}


TOOL = {
    "name": "enviar_decision",
    "description": "Envía tu decisión del día.",
    "input_schema": {"type": "object", "properties": {
        "lectura_mercado": {"type": "string", "description": "2-3 frases sobre lo que ves hoy desde tu método."},
        "compras": _lista("En orden de preferencia. Vacía si no quieres comprar.", {
            "ticker": _T,
            "tipo": {"type": "string", "enum": ["normal", "ampliacion", "excepcion"]},
            "motivo": {"type": "string", "description": "Qué señales cumple, citando sus valores (2-3 frases)."},
            "por_que_este": {"type": "string", "description": "Por qué lo prefieres a los demás candidatos (1-2 frases)."},
            "regla_rota": {"type": "string", "description": "Solo si es excepción: qué regla rompes y por qué compensa."},
            "en_sencillo": _S}, ["ticker", "tipo", "motivo", "por_que_este", "en_sencillo"]),
        "ventas": _lista("Ventas por tu criterio, sin señal obligatoria.",
                         {"ticker": _T, "motivo": _T, "en_sencillo": _S}, ["ticker", "motivo", "en_sencillo"]),
        "aguantar": _lista("Excepción: posición con señal de salida (no stop) que prefieres mantener. Máximo una.",
                           {"ticker": _T, "motivo": _T, "en_sencillo": _S}, ["ticker", "motivo", "en_sencillo"]),
        "revision_cartera": _lista("Una entrada por posición.", {
            "ticker": _T, "sigue_valido": {"type": "boolean", "description": "¿Sigue siendo cierto el motivo de compra?"},
            "comentario": _T}, ["ticker", "sigue_valido", "comentario"]),
        "descartes": _lista("Los 2 mejores candidatos que cumplen todo y NO compras (menos si no los hay).",
                            {"ticker": _T, "motivo": _T}, ["ticker", "motivo"]),
    }, "required": ["lectura_mercado", "compras", "ventas", "aguantar", "revision_cartera", "descartes"]},
}

PERSONA = {
    "A": """Eres "El Surfista", un analista técnico de seguimiento de tendencia.
Tu idea: lo que lleva una tendencia sólida tiende a mantenerla. Te subes a la ola y te bajas cuando rompe.
Entre los candidatos prefieres ADX alto, señal reciente, impulso (MACD) claro y poca volatilidad, y
desconfías de los que ya han subido demasiado.""",
    "B": """Eres "El Contrarian", un analista técnico de reversión a la media.
Tu idea: una empresa sana que cae de golpe pocos días tiende a rebotar hacia su media de 20.
Entre los candidatos prefieres la sobreventa más extrema, lejos por encima de la media de 200, y
desconfías de caídas de 20 días muy grandes (parecen estructurales) y de repetir sector.""",
}

REGLAS = f"""
CÓMO FUNCIONA (lo comprueba el código):
- Las señales son OBLIGATORIAS. Solo ves como candidatos los valores que las cumplen todas. Las salidas
  obligatorias y los stops los ejecuta el código: te los enseño, no tienes que repetirlos.
- Tú decides qué candidatos comprar y en qué orden, o ninguno. NO decides el tamaño: lo calcula el código.
- Tu lista la ejecutan varias carteras con distinto riesgo. Máximo {config.MAX_NUEVAS_DIA} valores nuevos al día, {config.POS_NUEVO} posiciones y
  {config.MAX_OPS} operaciones al día (las ventas cuentan). Respeta el límite por sector que te indico. Pon más de {config.MAX_NUEVAS_DIA} compras solo si quieres suplentes.
- AMPLIACIÓN: solo valores marcados como ampliables; va con la mitad del tamaño.
- EXCEPCIÓN: como mucho una por semana, si te digo que está disponible y ves una razón clara: comprar un "casi
  candidato" (mitad de tamaño) o aguantar una señal de salida que no sea stop. Explica siempre qué regla rompes
  y por qué. Lo normal es no usarla.
- MACD negativo en una posición es un AVISO: decide si vendes y no lo llames "pausa" sin más datos.
- Te recuerdo el motivo de cada compra: di si sigue siendo cierto. No inventes otro para quedarte.
- Comisión del {base.COMMISSION:.1%} por operación. No operar es válido.
- Usa solo los datos que te doy; no supongas noticias. Te lee alguien que está aprendiendo: sé breve y concreto.
Responde SIEMPRE llamando a la herramienta enviar_decision."""

COLS = ["close", "chg_1d_pct", "chg_20d_pct", "sma20", "sma50", "sma200", "sobre_sma200_pct", "rsi2", "rsi14",
        "adx14", "macd_atr", "atr_pct", "salto_atr", "sesiones_desde_senal"]


def _tabla(ts, fichas, sectores, extra=None, met="A"):
    cols = COLS if met == "A" else [c for c in COLS if c != "sesiones_desde_senal"]   # es la señal del Surfista
    if not ts:
        return "(ninguno)"
    filas = ["ticker,sector," + ",".join(cols) + (",condicion_que_falla" if extra else "")]
    for t in ts:
        f = fichas[t]
        filas.append(f"{t},{sectores[t]}," + ",".join(f"{f[c]:.2f}" if isinstance(f[c], float) else str(f[c]) for c in cols)
                     + (f",{extra[t]}" if extra else ""))
    return "\n".join(filas)


def contexto(met, fecha, carteras, posiciones, cands, casi, fichas, sectores, excepcion, nota="") -> str:
    return f"""SESIÓN {fecha} (datos al cierre)
{nota}

CARTERAS QUE EJECUTAN TU LISTA
{json.dumps(carteras, ensure_ascii=False, indent=1)}

POSICIONES (unión de las carteras)
{json.dumps(posiciones, ensure_ascii=False, indent=1) if posiciones else "(ninguna)"}

CANDIDATOS QUE CUMPLEN TODAS LAS SEÑALES
{_tabla(cands, fichas, sectores, met=met)}

EXCEPCIÓN DISPONIBLE ESTA SEMANA: {"sí" if excepcion else "no, ya está usada"}
{"CASI CANDIDATOS (fallan por poco en una sola condición)" + chr(10) + _tabla([t for t, _ in casi], fichas, sectores, dict(casi), met) if excepcion else ""}

Decide y llama a enviar_decision."""


def decidir(met: str, ctx: str) -> tuple[dict, dict]:
    import anthropic

    cli, uso = anthropic.Anthropic(), {"input_tokens": 0, "output_tokens": 0}
    msgs = [{"role": "user", "content": ctx}]
    for _ in range(2):
        m = cli.messages.create(model=base.MODEL, max_tokens=config.MAX_TOKENS, system=PERSONA[met] + "\n" + REGLAS,
                                tools=[TOOL], tool_choice={"type": "auto"}, messages=msgs)
        uso["input_tokens"] += m.usage.input_tokens
        uso["output_tokens"] += m.usage.output_tokens
        b = next((x for x in m.content if x.type == "tool_use"), None)
        if b is not None and m.stop_reason != "max_tokens":
            return b.input, uso
        msgs = msgs[:1] + [{"role": "assistant", "content": "(sin decisión válida)"},
                           {"role": "user", "content": "Envía tu decisión completa y más breve llamando a enviar_decision."}]
    raise RuntimeError("Claude no envió una decisión completa tras dos intentos")


def decidir_reglas(met: str, cands: list[str], casi: list, excepcion: bool) -> tuple[dict, dict]:
    """Sustituto sin API para pruebas: compra los dos primeros y descarta los dos siguientes."""
    m = "[simulado] cumple todas las señales; no lo ha elegido Claude"
    return {"lectura_mercado": "[simulado] decisión por reglas, sin Claude",
            "compras": [{"ticker": t, "tipo": "normal", "motivo": m, "por_que_este": "[simulado] primero de la lista",
                         "en_sencillo": "[simulado] encaja con el método"} for t in cands[:2]],
            "ventas": [], "aguantar": [], "revision_cartera": [],
            "descartes": [{"ticker": t, "motivo": "[simulado] siguiente de la lista"} for t in cands[2:4]]}, {}
