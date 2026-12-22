"""Reglamento del segundo torneo. Lo que no está aquí (comisión, capital...) viene de torneo.config."""
from pathlib import Path

DIR = Path(__file__).resolve().parent
ROOT = DIR.parent

# modo -> (carpeta de estado, primera sesión, última sesión, fin del relleno con SPY)
# El relleno se vende en la apertura de la primera sesión >= "fin del relleno".
MODOS = {
    "oficial": (ROOT / "state2", "2026-12-28", "2027-02-26", "2027-01-11"),
    "ensayo": (ROOT / "state2_ensayo", "2026-12-21", "2026-12-24", "2026-12-24"),
    "prueba": (ROOT / "state2_prueba", "2026-11-30", "2026-12-18", "2026-12-14"),   # reglas fijas, sin API
}

MONOS = 10              # por método y tamaño
SEMILLA = 20261228      # sorteos reproducibles
POS_NUEVO, POS_CLASICO = 12, 10
PESO_MONO_CLASICO = 0.065
RIESGOS = {"050": 0.0050, "065": 0.0065}
TOPE = 0.20
MAX_OPS = 5
MAX_NUEVAS_DIA = 2
# Límites por sector: máximo de valores y máximo de lo invertido. El Nasdaq es concentrado por naturaleza.
MAX_SECTOR, MAX_SECTOR_NASDAQ = 3, 5
# Máximo de lo invertido en un sector. Con poca inversión se mide como si hubiera un 50 % invertido
# (si no, la primera compra ya sería el 100 % de lo invertido y nunca se podría empezar).
TOPE_SECTOR, TOPE_SECTOR_NASDAQ, SUELO_INVERTIDO = 0.30, 0.50, 0.50
VETO_STOP = 20          # sesiones sin recomprar tras un stop (Contrarian)
CASI = 3                # "casi candidatos" que se enseñan para una posible excepción
MIN_COBERTURA = 0.90    # parte mínima de valores con precio de hoy para jugar la sesión
MAX_TOKENS = 8000
