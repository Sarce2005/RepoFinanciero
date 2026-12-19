"""Valores que compraron la cartera mediana y la mejor del backtest (tamaño nuevo, stop 2xATR).

Uso: python tools/ver_carteras.py
"""
import backtest_stops as b
import numpy as np
import pandas as pd

tickers = pd.read_csv(b.ROOT / "torneo" / "lista_fija.csv")["ticker"].tolist()
precios = b.descargar(tickers + ["SPY"])
spy = precios.pop("SPY")
dias = spy.index[spy.index >= spy.index[-1] - pd.DateOffset(years=b.ANOS)]
m, nombres = b.preparar(precios, dias), list(precios)
tam = b.TAMANOS["Nuevo: 12 pos., riesgo 0,65 %"]
r = [b.jugar(m, dias, b.STOPS["2xATR"], tam, s) for s in range(b.SEMILLAS)]
g = np.array([100 * (x["curva"][-1] ** (252 / (len(dias) - 1)) - 1) for x in r])
orden = np.argsort(g)
print(f"MEDIANA de las 30: {np.median(g):.1f}")
for titulo, s in (("MEDIA", orden[b.SEMILLAS // 2]), ("MEJOR", orden[-1])):
    x = r[s]
    tot = {}
    for j, v in [*((j, sum(v)) for j, v in x["gan"].items()), *x["abiertas"].items()]:
        tot[j] = tot.get(j, 0) + 100 * v
    print(f"== {titulo} semilla {s} anual {g[s]:.1f} final {100 * x['curva'][-1]:.1f} "
          f"suma {sum(tot.values()):.1f} ventas {len(x['ops'])} valores {len(tot)}")
    print("TODOS", " ".join(sorted(nombres[j] for j in tot)))
    print("ABIERTAS", " ".join(sorted(nombres[j] for j in x["abiertas"])))
    top = sorted(tot.items(), key=lambda kv: -kv[1])
    print("MAS", " ".join(f"{nombres[j]}:{v:+.1f}" for j, v in top[:10]))
    print("MENOS", " ".join(f"{nombres[j]}:{v:+.1f}" for j, v in top[-5:]))
