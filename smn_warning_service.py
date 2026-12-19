"""Sistema de "Alertas y Advertencias" de SMN (pronostico de riesgo por
zona a 3 dias, visible en https://www.smn.gob.ar/alertas) -- un tercer
sistema de SMN, separado del CAP (weather_alert_scraper.py) y del aviso a
muy corto plazo (short_term_alert_scraper.py). Ninguno de esos dos ve esta
data: se descubrio el 2026-12-08 investigando por que un aviso real
(tormenta, Bahia Blanca, nivel Amarillo) no aparecia en la webapp pese a
estar vigente en SMN.

La pagina www.smn.gob.ar esta detras de un challenge de Cloudflare que
bloquea cualquier fetch automatico, pero la API que la alimenta
(ws1.smn.gob.ar) es publica para el endpoint de detalle por zona -- se
encontro mirando el Network tab del navegador. Otros endpoints del mismo
host (listado de zonas, de eventos) devuelven 401 -- no hay forma de
descubrir area_id o nombres de fenomeno mas que mirando la pagina real.

Estado deliberadamente PARCIAL, documentado para no prometer de mas:
- WARNING_ZONES solo tiene las 2 zonas identificadas hasta ahora (Costa de
  Bahia Blanca y Zona serrana de Pringles/Suarez/Saavedra/Tornquist) --
  Adolfo Alsina, Guamini, Patagones, Puan y Tres Arroyos todavia no tienen
  su area_id. Se agregan de a uno a medida que se identifiquen (clickeando
  la zona en el mapa real y mirando el Network tab).
- Solo se reporta el fenomeno Tormenta (event_id 41), confirmado contra el
  texto real de la pagina. El resto de los event_id que aparecen en la
  respuesta (37, 54, 39, 40, 42, 45, 46, 47 -- Lluvia/Nevada/Viento/Viento
  zonda/Niebla/Polvo/Humo/Ceniza volcanica) no estan confirmados: no se
  reportan para no ponerle el nombre de fenomeno equivocado a una alerta
  real.
- Solo se reporta nivel 3 (confirmado = Amarillo, por el texto "Amarillo:"
  en la pagina real). 1 es el baseline sin alerta. No se sabe que
  significan 2, 4, 5, etc. todavia -- se loguean si aparecen, pero no se
  reportan con un color adivinado.
"""

import json
import logging
import sqlite3
import time
from datetime import date
from typing import Optional
from urllib.request import urlopen

logger = logging.getLogger(__name__)

DB_PATH = "weather_alerts.sqlite"
WARNING_API_BASE = "https://ws1.smn.gob.ar/v1/warning/alert/area"

# area_id -> partidos que cubre esa zona. Ver docstring del modulo.
WARNING_ZONES = {
    760: ["Bahia Blanca", "Coronel Dorrego", "Coronel Rosales", "Villarino", "Monte Hermoso"],
    784: ["Coronel Pringles", "Coronel Suarez", "Saavedra", "Tornquist"],
}

EVENT_TORMENTA = 41
CONFIRMED_LEVELS = {3: "Amarillo"}  # nivel -> nombre de color, solo los confirmados


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS smn_warning_cache (
              area_id     INTEGER PRIMARY KEY,
              raw_json    TEXT    NOT NULL,
              fetched_at  INTEGER NOT NULL
            )
        """)


def fetch_zone(area_id: int) -> Optional[dict]:
    try:
        with urlopen(f"{WARNING_API_BASE}/{area_id}", timeout=20) as r:
            return json.loads(r.read())
    except Exception:
        logger.warning("SMN warning API: error consultando area %s", area_id)
        return None


def refresh() -> dict:
    """Refresca el cache de cada zona configurada. Llamado solo desde el
    scheduler (bbs_system.tick), nunca desde una consulta de usuario."""
    init_db()
    result = {}
    for area_id in WARNING_ZONES:
        data = fetch_zone(area_id)
        if data is None:
            result[area_id] = "error"
            continue
        with _connect() as conn:
            conn.execute(
                "INSERT INTO smn_warning_cache (area_id, raw_json, fetched_at) VALUES (?, ?, ?) "
                "ON CONFLICT(area_id) DO UPDATE SET raw_json = excluded.raw_json, fetched_at = excluded.fetched_at",
                (area_id, json.dumps(data), int(time.time())),
            )
        result[area_id] = "ok"
    return result


def _tormenta_today(zone_data: dict, today_str: str) -> Optional[dict]:
    """Si hoy hay Tormenta en nivel confirmado para esta zona, devuelve
    {level, label, description, instruction, dayparts} -- si no, None.
    Nunca devuelve un fenomeno o nivel no confirmado (ver docstring)."""
    for day in zone_data.get("warnings", []):
        if day.get("date") != today_str:
            continue
        for event in day.get("events", []):
            if event.get("id") != EVENT_TORMENTA:
                continue
            level = event.get("max_level")
            label = CONFIRMED_LEVELS.get(level)
            if label is None:
                if level and level > 1:
                    logger.info(
                        "SMN warning: nivel %s sin confirmar para Tormenta (no reportado)", level
                    )
                return None

            desc, instr = None, None
            for report in zone_data.get("reports", []):
                if report.get("event_id") != EVENT_TORMENTA:
                    continue
                for lvl in report.get("levels", []):
                    if lvl.get("level") == level:
                        desc = lvl.get("description")
                        instr = lvl.get("instruction")

            dayparts_es = {"early_morning": "madrugada", "morning": "mañana",
                           "afternoon": "tarde", "night": "noche"}
            active_parts = [
                dayparts_es[k] for k, v in (event.get("levels") or {}).items()
                if v == level and k in dayparts_es
            ]
            return {
                "level": level, "label": label,
                "description": desc, "instruction": instr,
                "dayparts": active_parts,
            }
    return None


def get_current_partido_alerts() -> dict:
    """Lee el cache ya guardado (nunca dispara una consulta de red) y
    devuelve {partido: [{title, severity_label, dayparts, description}]}
    solo para Tormenta/nivel Amarillo vigente HOY, en las zonas ya
    identificadas (ver WARNING_ZONES)."""
    today_str = date.today().isoformat()
    result: dict = {}
    init_db()
    with _connect() as conn:
        rows = conn.execute("SELECT area_id, raw_json FROM smn_warning_cache").fetchall()
    cache = {r["area_id"]: json.loads(r["raw_json"]) for r in rows}

    for area_id, partidos in WARNING_ZONES.items():
        zone_data = cache.get(area_id)
        if not zone_data:
            continue
        alert = _tormenta_today(zone_data, today_str)
        if not alert:
            continue
        for partido in partidos:
            result.setdefault(partido, []).append(alert)
    return result
