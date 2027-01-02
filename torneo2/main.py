"""python -m torneo2.main run --modo oficial|ensayo|prueba [--dry-run]  |  ... panel --modo ... <carpeta>  |  ... diario --modo ... <fichero.md>"""
from __future__ import annotations

import argparse
import logging
import time
from pathlib import Path

import pandas as pd

from torneo import data

from . import config, motor, panel


def cerrado(md):
    """Quita la vela de hoy si Wall Street aún no ha cerrado."""
    ny = pd.Timestamp.now(tz="America/New_York")
    hoy = ny.tz_localize(None).normalize()
    if md.as_of >= hoy and ny.hour * 60 + ny.minute < 16 * 60 + 15:
        return md.truncate(hoy - pd.Timedelta(days=1))
    return md


def descargar(intentos: int = 4):
    t = pd.read_csv(config.DIR / "lista.csv", keep_default_na=False)["ticker"].tolist() + ["SPY", "QQQ"]
    uni = pd.DataFrame({"ticker": t, "market": "US", "ccy": "USD"})
    for k in range(intentos):
        try:
            md = data.download(uni)
            if {"SPY", "QQQ"} <= set(md.prices) and len(md.prices) >= config.MIN_COBERTURA * len(t) and md.bench.notna().any().all() and md.fx.notna().any():
                return cerrado(md)
            logging.warning("Descarga incompleta: %d de %d valores", len(md.prices), len(t))
        except Exception as e:  # noqa: BLE001
            logging.warning("Descarga fallida: %s", e)
        time.sleep(60 * (k + 1))
    raise SystemExit("Yahoo no ha dado datos suficientes; la próxima ejecución recuperará la sesión.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("orden", choices=["run", "panel", "diario"])
    ap.add_argument("salida", nargs="?", default="panel")
    ap.add_argument("--modo", choices=list(config.MODOS), required=True)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if a.orden == "run":
        _, ini, fin, _ = config.MODOS[a.modo]
        hoy = str(pd.Timestamp.now(tz="America/New_York").date())
        if a.modo == "oficial" and not ini <= hoy <= str((pd.Timestamp(fin) + pd.Timedelta(days=7)).date()):
            print(f"Fuera de fechas ({ini} a {fin}): nada que hacer")
            return
        n = motor.ejecutar_modo(descargar(), a.modo, a.dry_run or a.modo == "prueba")
        print(f"{n} sesiones jugadas")
    elif a.orden == "panel":
        panel.exportar(config.MODOS[a.modo][0], Path(a.salida))
    else:
        from . import diario   # aquí, para que un fallo del diario nunca impida jugar la sesión
        estado, ini, fin, _ = config.MODOS[a.modo]
        diario.escribir(estado, Path(a.salida), ini, fin)
        print(f"Diario escrito en {a.salida}")


if __name__ == "__main__":
    main()
