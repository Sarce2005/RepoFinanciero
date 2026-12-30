"""Copia de muestra de los precios del torneo 2. No la usa el motor y no cambia ningún torneo.

python -m tools.copia_datos <carpeta>  ->  precios.csv.gz, mercado.csv y LEEME.txt
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

from torneo2.main import descargar


def guardar(md, salida: Path) -> int:
    salida.mkdir(parents=True, exist_ok=True)
    precios = pd.concat(md.prices, names=["ticker", "fecha"]).reset_index()
    precios.to_csv(salida / "precios.csv.gz", index=False)
    mercado = md.bench.assign(EURUSD=md.fx).rename_axis("fecha")
    mercado.to_csv(salida / "mercado.csv")
    (salida / "LEEME.txt").write_text(
        f"Datos de Yahoo Finance hasta la sesión del {md.as_of:%Y-%m-%d}, un año de historia.\n"
        f"Valores: {len(md.prices)}. Precios ajustados por dividendos y splits, en USD.\n"
        "Es una descarga aparte: puede diferir ligeramente de la que usó el motor ese día.\n",
        encoding="utf-8")
    return len(precios)


if __name__ == "__main__":
    print(guardar(descargar(), Path(sys.argv[1])), "filas guardadas")
