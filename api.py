"""
SOMesh BBS REST API
Expone topología de la mesh, árbol de nodos y estadísticas.

Endpoints:
  GET /api/mesh/nodes                         — lista todos los nodos conocidos
  GET /api/mesh/neighbors/<node_id_or_name>   — vecinos directos de un nodo
  GET /api/mesh/tree/<node_id_or_name>        — árbol recursivo desde un nodo raíz
"""

import calendar
import datetime
import os
import ipaddress
import json
import math
import time
import sqlite3
import urllib.request
import urllib.error
from flask import Flask, jsonify, abort, request, send_from_directory
from flask_cors import CORS

import announcement
import curated_relay_hints
import edes_scraper
import firms_service
import short_term_alert_scraper
import traffic_stats
import tropocast_service
import weather_alert_service
import smn_warning_service

app = Flask(__name__)
CORS(app)


DB_PATH = "/home/daniel/bbs/meshsentinel/traffic_stats.sqlite"
MAX_DEPTH = 8
BBS_LAT  = -38.719946
BBS_LON  = -62.255695


def _migrate():
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    for col, typedef in [
        ("hops_from_bbs", "INTEGER"), ("snr_from_bbs", "REAL"),
        ("lat", "REAL"), ("lon", "REAL"),
        ("altitude", "INTEGER"), ("position_ts", "INTEGER"),
        ("altitude_override", "REAL"),
    ]:
        try:
            cur.execute(f"ALTER TABLE node_stats ADD COLUMN {col} {typedef}")
        except Exception:
            pass
    # Tabla de actividad por canal (creada si no existe, compatible con DBs viejas)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS channel_activity (
      id          INTEGER PRIMARY KEY AUTOINCREMENT,
      ts          INTEGER NOT NULL,
      channel_idx INTEGER NOT NULL DEFAULT 0,
      node_id     TEXT    NOT NULL,
      portnum     TEXT,
      text_len    INTEGER NOT NULL DEFAULT 0
    )
    """)
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_chanact_idx_ts ON channel_activity(channel_idx, ts DESC)"
    )
    cur.execute("""
    CREATE TABLE IF NOT EXISTS visit_log (
      id  INTEGER PRIMARY KEY AUTOINCREMENT,
      ts  INTEGER NOT NULL,
      ip  TEXT    NOT NULL,
      ua  TEXT    NOT NULL DEFAULT ''
    )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_visit_ts ON visit_log(ts DESC)")
    cur.execute("""
    CREATE TABLE IF NOT EXISTS game_log (
      id  INTEGER PRIMARY KEY AUTOINCREMENT,
      ts  INTEGER NOT NULL,
      ip  TEXT    NOT NULL
    )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_game_ts ON game_log(ts DESC)")
    cur.execute("""
    CREATE TABLE IF NOT EXISTS contact_click_log (
      id    INTEGER PRIMARY KEY AUTOINCREMENT,
      ts    INTEGER NOT NULL,
      ip    TEXT    NOT NULL,
      kind  TEXT    NOT NULL
    )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_contact_click_ts ON contact_click_log(ts DESC)")
    cur.execute("""
    CREATE TABLE IF NOT EXISTS ip_country (
      ip          TEXT PRIMARY KEY,
      country     TEXT NOT NULL DEFAULT '??',
      fetched_ts  INTEGER NOT NULL
    )
    """)
    con.commit()
    con.close()

_migrate()


def _get_country(ip: str) -> str:
    """Returns ISO-3166 2-letter country code. Caches in ip_country table. Returns 'LO' for local IPs."""
    try:
        addr = ipaddress.ip_address(ip)
        if addr.is_private or addr.is_loopback or addr.is_link_local:
            return "LO"
    except ValueError:
        return "??"

    con = _con()
    row = con.execute("SELECT country FROM ip_country WHERE ip = ?", (ip,)).fetchone()
    if row:
        con.close()
        return row[0]

    country = "??"
    try:
        req = urllib.request.urlopen(
            f"http://ip-api.com/json/{ip}?fields=countryCode", timeout=4
        )
        data = json.loads(req.read())
        country = data.get("countryCode", "??") or "??"
    except Exception:
        pass

    try:
        con.execute(
            "INSERT OR REPLACE INTO ip_country(ip, country, fetched_ts) VALUES(?,?,?)",
            (ip, country, int(time.time()))
        )
        con.commit()
    except Exception:
        pass
    con.close()
    return country


# ─── helpers ────────────────────────────────────────────────────────────────

def _haversine_m(lat1, lon1, lat2, lon2):
    R = 6_371_000
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def _con():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def _q(sql, params=()):
    con = _con()
    cur = con.execute(sql, params)
    rows = [dict(r) for r in cur.fetchall()]
    con.close()
    return rows


def _log_visit():
    forwarded = request.headers.get("X-Forwarded-For", "")
    ip = forwarded.split(",")[0].strip() if forwarded else (request.remote_addr or "")
    ua = request.headers.get("User-Agent", "")[:400]
    con = _con()
    con.execute("INSERT INTO visit_log(ts, ip, ua) VALUES(?,?,?)", (int(time.time()), ip, ua))
    con.commit()
    con.close()


def _resolve(node_id_or_name: str) -> str | None:
    """Resuelve nombre corto, nombre largo o ID a node_id."""
    for col in ("node_id", "short_name", "long_name"):
        rows = _q(f"SELECT node_id FROM node_stats WHERE LOWER({col}) = LOWER(?)",
                  (node_id_or_name,))
        if rows:
            return rows[0]["node_id"]
    return None


def _node_info(node_id: str) -> dict:
    now = int(time.time())
    since_24h = now - 86400

    base = _q("""
        SELECT node_id, short_name, long_name,
               last_seen_ts, hops_from_bbs, snr_from_bbs,
               packets_total, errors_total
        FROM node_stats WHERE node_id = ?
    """, (node_id,))

    if not base:
        return {"node_id": node_id}

    b = dict(base[0])
    b["last_seen_mins_ago"] = (
        round((now - b["last_seen_ts"]) / 60) if b.get("last_seen_ts") else None
    )

    dm = _q("""
        SELECT ROUND(AVG(channel_util), 1) AS avg_chutil,
               battery_level, voltage
        FROM device_metrics
        WHERE node_id = ? AND ts >= ?
        ORDER BY ts DESC LIMIT 1
    """, (node_id, since_24h))

    if dm and dm[0].get("avg_chutil") is not None:
        b["channel_util_avg_24h"] = dm[0]["avg_chutil"]
    if dm and dm[0].get("battery_level") is not None:
        b["battery_level"]  = dm[0]["battery_level"]
        b["voltage"]        = dm[0]["voltage"]

    return b


def _direct_neighbors(node_id: str) -> list:
    return _q("""
        SELECT neighbor, snr, snr_reverse, times_seen, last_updated_ts
        FROM node_neighbors
        WHERE reporter = ?
        ORDER BY snr DESC NULLS LAST
    """, (node_id,))


def _build_tree(node_id: str, visited: set, depth: int = 0,
                link: dict = None) -> dict:
    now = int(time.time())
    node = _node_info(node_id)
    visited.add(node_id)

    if link:
        node["snr_to_parent"]   = link.get("snr")
        node["snr_from_parent"] = link.get("snr_reverse")
        node["link_stability"]  = link.get("times_seen")
        node["link_age_mins"]   = (
            round((now - link["last_updated_ts"]) / 60)
            if link.get("last_updated_ts") else None
        )

    if depth >= MAX_DEPTH:
        node["children"]   = []
        node["_truncated"] = True
        return node

    neighbors = _direct_neighbors(node_id)
    children  = []
    for n in neighbors:
        nid = n["neighbor"]
        if nid in visited:
            continue
        children.append(_build_tree(nid, visited, depth + 1, link=n))

    node["children"] = children
    return node


def _freshness() -> dict:
    now  = int(time.time())
    rows = _q("""
        SELECT MIN(last_updated_ts) AS oldest,
               MAX(last_updated_ts) AS newest,
               COUNT(*)             AS total
        FROM node_neighbors
    """)

    if not rows or not rows[0]["total"]:
        return {
            "total_links": 0,
            "warning": "Sin datos de neighborinfo aún. Esperá ~15 min tras reiniciar.",
        }

    r = rows[0]
    oldest_mins = round((now - r["oldest"]) / 60) if r["oldest"] else None
    newest_mins = round((now - r["newest"]) / 60) if r["newest"] else None

    result = {
        "total_links":      r["total"],
        "oldest_link_mins": oldest_mins,
        "newest_link_mins": newest_mins,
    }
    if oldest_mins and oldest_mins > 30:
        result["warning"] = (
            f"Algunos links tienen {oldest_mins} min, pueden estar desactualizados"
        )
    return result


# ─── endpoints ──────────────────────────────────────────────────────────────

@app.get("/api/mesh/graph")
def get_graph():
    now = int(time.time())
    # Sin filtro de tiempo: igual que /api/mesh/nodes y que node_neighbors (edges),
    # que tampoco filtran. El frontend (MapView) ya se encarga de desvanecer los
    # nodos viejos por opacidad en vez de ocultarlos — filtrar acá dejaba el mapa
    # vacío entero en horarios de poco tráfico (madrugada) aunque los nodos sí
    # existieran, solo que con last_seen > 2hs.
    nodes = _q("""
        SELECT ns.node_id, ns.short_name, ns.long_name, ns.role,
               ns.last_seen_ts, ns.hops_from_bbs, ns.snr_from_bbs,
               ns.packets_total, ns.errors_total,
               ns.lat, ns.lon, ns.altitude, ns.position_ts, ns.altitude_override,
               (SELECT COUNT(*) FROM node_neighbors WHERE reporter = ns.node_id) AS neighbor_count
        FROM node_stats ns
        ORDER BY ns.last_seen_ts DESC
    """)
    for n in nodes:
        n["last_seen_mins_ago"] = (
            round((now - n["last_seen_ts"]) / 60) if n.get("last_seen_ts") else None
        )

    edges = _q("""
        SELECT reporter, neighbor, snr, snr_reverse, times_seen, last_updated_ts
        FROM node_neighbors
        ORDER BY times_seen DESC
    """)
    for e in edges:
        e["age_mins"] = (
            round((now - e["last_updated_ts"]) / 60) if e.get("last_updated_ts") else None
        )

    return jsonify({
        "nodes": nodes,
        "edges": edges,
        "node_count": len(nodes),
        "edge_count": len(edges),
        "graph_freshness": _freshness(),
    })


# Clave para poder fijar a mano la altura de un nodo en el mapa 3D (pisa
# relieve y altura reportada por GPS). Sin esto, cualquiera con devtools en
# la web pública podría pisar la altura de cualquier nodo.
MESH3D_OVERRIDE_SECRET = "cUWzrYjHfo2B3vBc-e0rDh0P"


@app.post("/api/mesh/altitude-override")
def set_altitude_override():
    data = request.get_json(silent=True) or {}
    if data.get("secret") != MESH3D_OVERRIDE_SECRET:
        return jsonify({"error": "forbidden"}), 403

    node_id = data.get("node_id")
    if not node_id:
        return jsonify({"error": "node_id requerido"}), 400

    altitude = data.get("altitude")
    if altitude is not None:
        try:
            altitude = float(altitude)
        except (TypeError, ValueError):
            return jsonify({"error": "altitude inválida"}), 400

    con = sqlite3.connect(DB_PATH)
    cur = con.execute(
        "UPDATE node_stats SET altitude_override = ? WHERE node_id = ?",
        (altitude, node_id),
    )
    con.commit()
    found = cur.rowcount > 0
    con.close()

    if not found:
        return jsonify({"error": f"nodo '{node_id}' no encontrado"}), 404

    return jsonify({"ok": True, "node_id": node_id, "altitude_override": altitude})


@app.get("/api/mesh/nodes")
def get_nodes():
    now   = int(time.time())
    rows  = _q("""
        SELECT ns.node_id, ns.short_name, ns.long_name,
               ns.last_seen_ts, ns.hops_from_bbs, ns.snr_from_bbs,
               ns.packets_total, ns.errors_total,
               (SELECT COUNT(*) FROM node_neighbors WHERE reporter = ns.node_id) AS neighbor_count
        FROM node_stats ns
        ORDER BY ns.last_seen_ts DESC
    """)
    for r in rows:
        r["last_seen_mins_ago"] = (
            round((now - r["last_seen_ts"]) / 60) if r.get("last_seen_ts") else None
        )
    return jsonify({"nodes": rows, "count": len(rows)})


@app.get("/api/mesh/neighbors/<path:node_id_or_name>")
def get_neighbors(node_id_or_name):
    node_id = _resolve(node_id_or_name)
    if not node_id:
        abort(404, description=f"Nodo '{node_id_or_name}' no encontrado")

    now       = int(time.time())
    neighbors = _direct_neighbors(node_id)
    result    = []

    for n in neighbors:
        info = _node_info(n["neighbor"])
        info["snr"]            = n["snr"]
        info["snr_reverse"]    = n["snr_reverse"]
        info["link_stability"] = n["times_seen"]
        info["link_age_mins"]  = (
            round((now - n["last_updated_ts"]) / 60)
            if n.get("last_updated_ts") else None
        )
        result.append(info)

    return jsonify({
        "node":      node_id,
        "neighbors": result,
        "count":     len(result),
    })


@app.get("/api/mesh/tree/<path:node_id_or_name>")
def get_tree(node_id_or_name):
    node_id = _resolve(node_id_or_name)
    if not node_id:
        abort(404, description=f"Nodo '{node_id_or_name}' no encontrado")

    visited   = set()
    tree_data = _build_tree(node_id, visited)

    return jsonify({
        "root":             node_id,
        "graph_freshness":  _freshness(),
        "tree":             tree_data,
    })


# ── Mapa en vivo (/mesh/live, experimental) ─────────────────────────────
# Lee mesh_live_events (traffic_stats.py), que interface.py escribe desde el
# mismo hook que ya alimenta channel_activity -- acá solo se lee, nunca se
# escribe. Sin link en la tabbar a propósito (ver el plan de /mesh/live).

LIVE_EVENTS_MAX_LIMIT = 500
LIVE_REPLAY_PAGE_MAX = 1000

# Ventana de vigencia para reusar un traceroute_paths ya existente como
# evidencia de ruta completa para un evento en vivo. No es un límite de
# protocolo (Meshtastic no ofrece "ruta completa" de ningún paquete común,
# ver investigación del 2026-11-03) sino una decisión de cuánto confiar en
# un traceroute viejo: la infraestructura fija (repetidores) casi no
# cambia de camino.
#
# Antes estaba en 6hs, calculado a partir de ORPHAN_TRACEROUTE_COOLDOWN
# (4hs, el mínimo entre re-trazados por gap-filling en interface.py) -- ese
# cooldown es un PISO, no una garantía de que se re-traza cada 4hs. Datos
# reales (nodos de Viedma, 2026-11-06): los re-trazados reales están
# separados por 11 a 80hs, bastante más que 6 -- con esa ventana, para la
# mayoría de los paquetes de esos nodos NO había ningún traceroute vigente
# en absoluto, cayendo a la línea recta origen->último salto (ver
# evidence_tier "neighbor" sin known_path) en vez de mostrar el camino real
# por los repetidores intermedios. 24hs es un balance: sigue sin ser
# "siempre" (un cambio real de topología en ese lapso no se reflejaría),
# pero cubre la cadencia real observada para nodos de infra fijos.
LIVE_TRACEROUTE_MAX_AGE_SECONDS = 24 * 3600


def _resolve_live_relay_node(relay_node_hint) -> str | None:
    if not relay_node_hint:
        return None
    try:
        return traffic_stats.resolve_relay_node(int(relay_node_hint, 16))
    except (TypeError, ValueError):
        return None


def _batch_live_known_paths(node_ids: set) -> dict:
    """Último traceroute_paths por node_id, para TODOS los node_ids de una
    tanda de eventos en una sola query -- no una por evento, porque
    /mesh/live/events y /mesh/live/replay/.../events sirven hasta 500-1000
    filas por request (Pi 3B+). GROUP BY target con MAX(ts) le devuelve a
    SQLite el path de la MISMA fila que tiene ese máximo (comportamiento
    documentado de SQLite para una columna "suelta" junto a un solo
    min()/max() en la consulta), así que no hace falta una subquery."""
    if not node_ids:
        return {}
    placeholders = ",".join("?" for _ in node_ids)
    rows = _q(
        f"SELECT target, path, MAX(ts) AS ts FROM traceroute_paths "
        f"WHERE target IN ({placeholders}) GROUP BY target",
        tuple(node_ids),
    )
    result = {}
    for r in rows:
        try:
            path = json.loads(r["path"])
        except (TypeError, ValueError):
            continue
        if isinstance(path, list) and len(path) >= 2:
            result[r["target"]] = (path, r["ts"])
    return result


def _batch_live_inferred_relays(node_ids: set) -> dict:
    """Para nodos con EXACTAMENTE un vecino conocido en node_neighbors
    (arista tratada como no dirigida, mismo criterio que
    traffic_stats._reachable_from), ese único vecino es el candidato
    "inferred" para el único salto que separó a ese origen del BBS -- no es
    el relay que el propio paquete reportó (no hay relay_node_hint
    resuelto, si lo hubiera ya sería known_route/neighbor), es una
    inferencia a partir del grafo real de NEIGHBORINFO. Con 2+ vecinos no
    hay forma de saber cuál usó ESTE paquete -- no se infiere nada,
    ambigüedad real no se resuelve adivinando (mismo criterio que
    resolve_relay_node)."""
    if not node_ids:
        return {}
    placeholders = ",".join("?" for _ in node_ids)
    rows = _q(
        f"SELECT reporter AS node_id, neighbor AS peer FROM node_neighbors WHERE reporter IN ({placeholders})"
        f" UNION "
        f"SELECT neighbor AS node_id, reporter AS peer FROM node_neighbors WHERE neighbor IN ({placeholders})",
        tuple(node_ids) + tuple(node_ids),
    )
    peers_by_node: dict = {}
    for r in rows:
        peers_by_node.setdefault(r["node_id"], set()).add(r["peer"])
    return {nid: next(iter(peers)) for nid, peers in peers_by_node.items() if len(peers) == 1}


def _live_evidence_tier(hops_consumed, relay_node_id: str | None) -> str:
    """Nunca se "inventa" una ruta -- ver la tabla de niveles de evidencia
    del plan de /mesh/live. "inferred" (grafo de vecinos, un solo candidato
    inequívoco) se resuelve aparte, en _format_live_event, solo cuando esta
    función ya devolvió "unknown" para hops_consumed == 1.

    hops_consumed == 1 con relay_node_id resuelto: el propio paquete trae
    quién hizo ESE único salto (mp.relay_node) -- origen->relay->BBS es el
    camino completo, evidencia directa, va como "known_route".

    hops_consumed > 1 con relay_node_id resuelto: ese mismo campo solo dice
    quién hizo el ÚLTIMO salto antes de llegar al BBS, no los saltos
    anteriores -- el camino real tiene más nodos que no conocemos. Se marca
    "neighbor" (evidencia parcial: sabemos de ESE tramo, no de la ruta
    entera) en vez de "known_route" para no dar a entender que conocemos
    el camino completo.

    Antes esto además exigía confirmar la pareja (origen, relay) en
    node_neighbors (vecinos reportados por NEIGHBORINFO) -- de más: el
    campo relay_node del paquete YA es evidencia directa de ese salto, no
    hace falta una segunda fuente independiente para confiar en él. Esa
    exigencia de más era la razón por la que un repetidor real (ver caso
    Nodo Estomba) no mostraba su actividad de reenvío."""
    if hops_consumed == 0:
        return "direct"
    if hops_consumed is not None and hops_consumed > 0 and relay_node_id is not None:
        return "known_route" if hops_consumed == 1 else "neighbor"
    return "unknown"


def _format_live_event(row: dict, known_paths: dict, inferred_relays: dict) -> dict:
    hops_consumed = row.get("hops_consumed")
    relay_node_id = _resolve_live_relay_node(row.get("relay_node_hint"))

    # Con ruteo por inundación, el mismo nodo puede llegar al BBS por
    # caminos de distinto largo en paquetes distintos -- el traceroute
    # guardado es UN camino posible, no necesariamente el de ESTE paquete
    # puntual. hop_count_matches dice si coincide exacto.
    known_path = None
    hop_count_matches = False
    if hops_consumed is not None and hops_consumed > 0:
        entry = known_paths.get(row["node_id"])
        if entry is not None:
            path, path_ts = entry
            if row["ts"] - path_ts <= LIVE_TRACEROUTE_MAX_AGE_SECONDS:
                known_path = path
                hop_count_matches = len(path) - 1 == hops_consumed

    if known_path is not None and hop_count_matches:
        tier = "known_route"
    elif hops_consumed == 1 and relay_node_id is not None:
        # Evidencia simple y fuerte -- el propio paquete dice quién hizo el
        # único salto -- gana aunque haya un traceroute cacheado de otro
        # largo, no tiene sentido preferir un dato viejo y desajustado por
        # sobre esto. Se descarta el known_path desparejado para no
        # mezclar un camino más largo con esta evidencia de un solo salto.
        known_path = None
        tier = "known_route"
    elif known_path is not None and hops_consumed is not None and hops_consumed > 1:
        # El traceroute guardado no es necesariamente LA ruta de este
        # paquete puntual, pero es geografía real de este mismo nodo (no
        # inventada) y mucho más creíble que una línea recta origen->último
        # salto confirmado -- caso real: nodos de Viedma, cuyo último salto
        # SIEMPRE resuelve a Estomba (relay_node_hint), pero jamás tienen
        # línea directa hasta ahí, van por Monte Hermoso/PAT1/etc. Se
        # muestra el camino completo igual, pero con la confianza bajada a
        # "neighbor" en vez de "known_route".
        tier = "neighbor"
    else:
        tier = _live_evidence_tier(hops_consumed, relay_node_id)
    # Sin relay_node_hint resuelto ni traceroute vigente: último recurso,
    # solo para el caso de un único salto (origen->relay->BBS sería el
    # camino COMPLETO, no un tramo parcial) y solo si el grafo de vecinos
    # no deja dudas de cuál fue ese relay -- ver _batch_live_inferred_relays.
    inferred_relay_id = None
    if tier == "unknown" and hops_consumed == 1:
        inferred_relay_id = inferred_relays.get(row["node_id"])
        if inferred_relay_id is not None:
            tier = "inferred"
    # Último, último recurso: conocimiento del terreno a mano del operador
    # (ver curated_relay_hints.py), explícitamente especulativo -- ni
    # siquiera el grafo de vecinos dio un candidato acá. A diferencia de
    # todos los tiers de arriba, NO se extiende hasta el BBS (ver
    # tierLineStyle("speculated") en MeshLiveMap.tsx): solo afirma "entra
    # por acá", no "este es el camino completo". Aplica para cualquier
    # cantidad de saltos, no solo 1 -- es una pista de topología general,
    # no la reconstrucción de la ruta de este paquete puntual.
    curated_relay_id = None
    if tier == "unknown" and hops_consumed is not None and hops_consumed > 0:
        curated_relay_id = curated_relay_hints.CURATED_RELAY_HINTS.get(row["node_id"])
        if curated_relay_id is not None:
            tier = "speculated"
    return {
        "id": row["id"],
        "ts": row["ts"],
        "node_id": row["node_id"],
        "short_name": row.get("short_name"),
        "long_name": row.get("long_name"),
        "lat": row.get("lat"),
        "lon": row.get("lon"),
        "portnum": row["portnum"],
        "channel_idx": row["channel_idx"],
        "channel_name": row.get("channel_name"),
        "is_encrypted": bool(row["is_encrypted"]),
        "is_broadcast": bool(row["is_broadcast"]),
        "rx_snr": row.get("rx_snr"),
        "rx_rssi": row.get("rx_rssi"),
        "hop_start": row.get("hop_start"),
        "hop_limit": row.get("hop_limit"),
        "hops_consumed": hops_consumed,
        "via_mqtt": bool(row["via_mqtt"]),
        "relay_node_id": relay_node_id,
        # Camino completo [BBS, relay1, ..., node_id] vía traceroute, solo
        # cuando hay uno vigente (ver _batch_live_known_paths) -- None no
        # significa "sin relay", significa "no se conoce el camino entero",
        # el frontend sigue teniendo relay_node_id para su propia aproximación.
        "known_path": known_path,
        # Candidato a relay sacado del grafo de vecinos (node_neighbors),
        # NO del propio paquete -- ver evidence_tier == "inferred" arriba.
        # Sigue siendo None para cualquier otro tier, incluido "unknown"
        # cuando ni siquiera el grafo de vecinos da un candidato único.
        "inferred_relay_id": inferred_relay_id,
        # Relay de infraestructura conocido a mano por el operador (ver
        # curated_relay_hints.py) -- explícitamente especulativo, el nivel
        # más débil de todos los que sí dibujan algo. None para cualquier
        # otro tier.
        "curated_relay_id": curated_relay_id,
        "evidence_tier": tier,
    }


def _format_live_events(rows: list) -> list:
    multi_hop_ids = {r["node_id"] for r in rows if (r.get("hops_consumed") or 0) > 0}
    known_paths = _batch_live_known_paths(multi_hop_ids)
    # El candidato "inferred" solo aplica a paquetes de 1 solo salto sin
    # relay_node_hint resuelto -- acotar la query de vecinos a esos nodos
    # nomás (no a multi_hop_ids entero) para no pedir vecinos de nodos que
    # ya tienen mejor evidencia o que no la van a usar igual.
    inferred_candidate_ids = {
        r["node_id"] for r in rows
        if r.get("hops_consumed") == 1 and not _resolve_live_relay_node(r.get("relay_node_hint"))
    }
    inferred_relays = _batch_live_inferred_relays(inferred_candidate_ids)
    return [_format_live_event(r, known_paths, inferred_relays) for r in rows]


@app.get("/api/mesh/live/events")
def get_live_events():
    since_id = request.args.get("since_id", 0, type=int)
    limit = min(request.args.get("limit", 200, type=int), LIVE_EVENTS_MAX_LIMIT)
    now = int(time.time())
    rows = _q("""
        SELECT mle.*, ns.short_name, ns.long_name, ns.lat, ns.lon
        FROM mesh_live_events mle
        LEFT JOIN node_stats ns ON ns.node_id = mle.node_id
        WHERE mle.id > ?
        ORDER BY mle.id ASC
        LIMIT ?
    """, (since_id, limit))
    events = _format_live_events(rows)
    return jsonify({
        "events": events,
        "last_id": events[-1]["id"] if events else since_id,
        "server_ts": now,
    })


@app.get("/api/mesh/live/events/latest_id")
def get_live_latest_id():
    """Para arrancar el cursor de "En vivo" en el presente de una, sin traer
    eventos -- /api/mesh/live/events?since_id=0 ordena ASC desde el más
    viejo que sobrevive en la tabla (hasta 7 días / 500mil filas, ver
    prune_live_events), así que su propio last_id NO es "ahora": es apenas
    `limit` filas más adelante que el evento más viejo guardado. Usarlo como
    cursor inicial hacía que el frontend se fuera "poniendo al día" de a
    tandas de eventos viejos cada POLL_MS, mostrando historial como si fuera
    tráfico recién llegado. Esto en cambio consulta MAX(id) directo, sin
    paginar nada."""
    row = _q("SELECT MAX(id) AS max_id FROM mesh_live_events")[0]
    return jsonify({"last_id": row["max_id"] or 0})


@app.get("/api/mesh/live/replay/dates")
def get_live_replay_dates():
    rows = _q("""
        SELECT DISTINCT date(ts, 'unixepoch', 'localtime') AS d
        FROM mesh_live_events
        ORDER BY d DESC
    """)
    return jsonify({"dates": [r["d"] for r in rows]})


@app.get("/api/mesh/live/replay/<date>")
def get_live_replay_day(date):
    rows = _q("""
        SELECT mle.node_id, ns.short_name, ns.long_name,
               COUNT(*) AS event_count, MIN(mle.ts) AS first_ts, MAX(mle.ts) AS last_ts
        FROM mesh_live_events mle
        LEFT JOIN node_stats ns ON ns.node_id = mle.node_id
        WHERE date(mle.ts, 'unixepoch', 'localtime') = ?
        GROUP BY mle.node_id
        ORDER BY last_ts DESC
    """, (date,))
    return jsonify({
        "date": date,
        "nodes": rows,
        "event_count_total": sum(r["event_count"] for r in rows),
    })


@app.get("/api/mesh/live/replay/<date>/events")
def get_live_replay_events(date):
    cursor = request.args.get("cursor", 0, type=int)
    limit = min(request.args.get("limit", 500, type=int), LIVE_REPLAY_PAGE_MAX)
    rows = _q("""
        SELECT mle.*, ns.short_name, ns.long_name, ns.lat, ns.lon
        FROM mesh_live_events mle
        LEFT JOIN node_stats ns ON ns.node_id = mle.node_id
        WHERE date(mle.ts, 'unixepoch', 'localtime') = ? AND mle.id > ?
        ORDER BY mle.id ASC
        LIMIT ?
    """, (date, cursor, limit))
    events = _format_live_events(rows)
    # len(events) == limit: puede haber más en este día, el cliente pide de
    # nuevo con ese cursor. Menos que limit: se llegó al final del día.
    next_cursor = events[-1]["id"] if len(events) == limit else None
    return jsonify({"events": events, "next_cursor": next_cursor})


@app.get("/api/mesh/live/heatmap")
def get_live_heatmap():
    window_mins = min(request.args.get("window_mins", 60, type=int), 24 * 60)
    since = int(time.time()) - window_mins * 60
    rows = _q("""
        SELECT mle.node_id, ns.lat, ns.lon, COUNT(*) AS weight
        FROM mesh_live_events mle
        JOIN node_stats ns ON ns.node_id = mle.node_id
        WHERE mle.ts >= ? AND ns.lat IS NOT NULL AND ns.lon IS NOT NULL
        GROUP BY mle.node_id
    """, (since,))
    return jsonify({
        "window_mins": window_mins,
        "points": rows,
        "max_weight": max((r["weight"] for r in rows), default=0),
        "generated_at": int(time.time()),
    })


@app.get("/api/channels")
def get_channels():
    now = int(time.time())
    since_24h = now - 86400
    channels = _q("""
        SELECT
            ca.channel_idx,
            COUNT(*)                                                        AS total_packets,
            COUNT(DISTINCT ca.node_id)                                      AS unique_nodes,
            MAX(ca.ts)                                                      AS last_ts,
            SUM(CASE WHEN ca.ts >= ? THEN 1 ELSE 0 END)                    AS packets_24h,
            SUM(CASE WHEN ca.portnum = 'TEXT_MESSAGE_APP' THEN 1 ELSE 0 END) AS text_packets,
            SUM(CASE WHEN ca.portnum = 'TEXT_MESSAGE_APP'
                      AND ca.ts >= ? THEN 1 ELSE 0 END)                    AS texts_24h
        FROM channel_activity ca
        GROUP BY ca.channel_idx
        ORDER BY ca.channel_idx
    """, (since_24h, since_24h))
    for c in channels:
        c["last_mins_ago"] = (
            round((now - c["last_ts"]) / 60) if c.get("last_ts") else None
        )
    return jsonify({"channels": channels, "count": len(channels)})


@app.get("/api/channels/<int:channel_idx>")
def get_channel_detail(channel_idx):
    now = int(time.time())
    activity = _q("""
        SELECT ca.ts, ca.node_id, ca.portnum, ca.text_len,
               ns.short_name, ns.long_name
        FROM channel_activity ca
        LEFT JOIN node_stats ns ON ns.node_id = ca.node_id
        WHERE ca.channel_idx = ?
        ORDER BY ca.ts DESC
        LIMIT 200
    """, (channel_idx,))
    for a in activity:
        a["mins_ago"] = round((now - a["ts"]) / 60) if a.get("ts") else None

    top_senders = _q("""
        SELECT ca.node_id, ns.short_name, ns.long_name,
               COUNT(*) AS packets, MAX(ca.ts) AS last_ts,
               SUM(CASE WHEN ca.portnum = 'TEXT_MESSAGE_APP' THEN 1 ELSE 0 END) AS text_packets
        FROM channel_activity ca
        LEFT JOIN node_stats ns ON ns.node_id = ca.node_id
        WHERE ca.channel_idx = ?
        GROUP BY ca.node_id
        ORDER BY packets DESC
        LIMIT 20
    """, (channel_idx,))
    for s in top_senders:
        s["last_mins_ago"] = (
            round((now - s["last_ts"]) / 60) if s.get("last_ts") else None
        )

    return jsonify({
        "channel_idx": channel_idx,
        "activity":    activity,
        "top_senders": top_senders,
    })


@app.get("/api/tracks/dates")
def get_track_dates():
    rows = _q("""
        SELECT DISTINCT date(ts, 'unixepoch', 'localtime') AS d
        FROM node_track
        ORDER BY d DESC
    """)
    return jsonify({"dates": [r["d"] for r in rows]})


@app.get("/api/tracks/<date>")
def get_track_nodes(date):
    # pts >= 2 EL MISMO DIA: dos puntos separados por varios dias no son
    # una trayectoria real (pueden ser dos apariciones sueltas sin relacion,
    # o directamente un fix GPS erroneo) -- conectarlos con una linea
    # mostraria un viaje que nunca pasó. Un nodo que solo aparece de vez
    # en cuando y nunca junta 2 puntos en un mismo dia correctamente no
    # tiene trayectoria real para mostrar ese dia.
    #
    # El nombre se completa con node_stats porque node_track solo guarda
    # una foto del nombre al momento de cada punto -- si ese dia puntual
    # el nombre todavia no se conocia (p.ej. el primer avistaje de un
    # nodo), queda NULL en node_track aunque node_stats ya lo tenga de
    # una aparicion anterior.
    rows = _q("""
        SELECT nt.node_id,
               COALESCE(nt.long_name, ns.long_name)   AS long_name,
               COALESCE(nt.short_name, ns.short_name) AS short_name,
               COUNT(*) AS pts, MIN(nt.ts) AS first_ts, MAX(nt.ts) AS last_ts
        FROM node_track nt
        LEFT JOIN node_stats ns ON ns.node_id = nt.node_id
        WHERE date(nt.ts, 'unixepoch', 'localtime') = ?
        GROUP BY nt.node_id
        HAVING pts >= 2
        ORDER BY last_ts DESC
    """, (date,))
    return jsonify({"nodes": rows})


@app.get("/api/tracks/<date>/<path:node_id>")
def get_track_points(date, node_id):
    rows = _q("""
        SELECT nt.lat, nt.lon, nt.altitude, nt.speed, nt.heading, nt.ts,
               nt.relay_node, nt.rx_snr, nt.hop_count,
               ns.short_name AS relay_short_name,
               ns.long_name  AS relay_long_name,
               ns.lat AS relay_lat,
               ns.lon AS relay_lon
        FROM node_track nt
        LEFT JOIN node_stats ns ON ns.node_id = nt.relay_node
        WHERE date(nt.ts, 'unixepoch', 'localtime') = ?
          AND nt.node_id = ?
        ORDER BY nt.ts ASC
    """, (date, node_id))
    for row in rows:
        rlat, rlon = row.pop("relay_lat", None), row.pop("relay_lon", None)
        if rlat is not None and rlon is not None:
            row["relay_distance_m"] = round(_haversine_m(row["lat"], row["lon"], rlat, rlon))
        else:
            row["relay_distance_m"] = None
    return jsonify({"points": rows})


@app.get("/api/tracks/path/<path:node_id>")
def get_track_path(node_id):
    rows = _q(
        "SELECT path, ts FROM traceroute_paths WHERE target = ? ORDER BY ts DESC LIMIT 1",
        (node_id,)
    )
    if not rows:
        return jsonify({"path": None, "ts": None})
    raw_path = json.loads(rows[0]["path"])
    enriched = []
    for nid in raw_path:
        info = _q("SELECT short_name, long_name FROM node_stats WHERE node_id = ?", (nid,))
        enriched.append({
            "node_id": nid,
            "short_name": info[0]["short_name"] if info else None,
            "long_name": info[0]["long_name"] if info else None,
        })
    return jsonify({"path": enriched, "ts": rows[0]["ts"]})


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def _fit_snr_distance_model():
    """Ajusta SNR = a + b*log10(dist_km) con nodos conocidos. Retorna (a, b, n, r2)."""
    rows = _q("""
        SELECT lat, lon, snr_from_bbs
        FROM node_stats
        WHERE lat IS NOT NULL AND lon IS NOT NULL AND snr_from_bbs IS NOT NULL
    """)
    points = []
    for r in rows:
        d = _haversine_km(BBS_LAT, BBS_LON, r["lat"], r["lon"])
        if d >= 0.05:  # ignorar nodos a menos de 50 m (mismo lugar que el BBS)
            points.append((math.log10(d), r["snr_from_bbs"]))

    n = len(points)
    if n < 3:
        return None, None, n, None

    x_vals = [p[0] for p in points]
    y_vals = [p[1] for p in points]
    x_mean = sum(x_vals) / n
    y_mean = sum(y_vals) / n

    num = sum((x - x_mean) * (y - y_mean) for x, y in zip(x_vals, y_vals))
    den = sum((x - x_mean) ** 2 for x in x_vals)
    if den == 0:
        return None, None, n, None

    b = num / den
    a = y_mean - b * x_mean

    ss_res = sum((y - (a + b * x)) ** 2 for x, y in zip(x_vals, y_vals))
    ss_tot = sum((y - y_mean) ** 2 for y in y_vals)
    r2 = 1 - ss_res / ss_tot if ss_tot > 0 else 0.0

    return a, b, n, r2


@app.get("/api/stats/distance/<path:node_id>")
def estimate_node_distance(node_id):
    snr_row = _q("""
        SELECT AVG(rx_snr) AS avg_snr, COUNT(*) AS samples
        FROM channel_activity
        WHERE node_id = ? AND rx_snr IS NOT NULL
    """, (node_id,))

    if not snr_row or snr_row[0]["avg_snr"] is None:
        return jsonify({"error": "Sin datos de SNR para este nodo. Esperá que mande paquetes nuevos."}), 404

    avg_snr = snr_row[0]["avg_snr"]
    samples  = snr_row[0]["samples"]

    a, b, ref_nodes, r2 = _fit_snr_distance_model()
    if a is None:
        return jsonify({"error": "No hay suficientes nodos de referencia para calibrar el modelo."}), 500
    if abs(b) < 0.01 or r2 < 0.2:
        return jsonify({
            "error": f"El modelo no tiene correlación suficiente para esta red (r²={round(r2, 3)}). "
                     "El SNR en LoRa depende más de obstáculos y condiciones que de la distancia."
        }), 422

    log_d = (avg_snr - a) / b
    dist_km = 10 ** log_d

    return jsonify({
        "node_id":                node_id,
        "estimated_distance_km":  round(dist_km, 2),
        "estimated_distance_m":   round(dist_km * 1000),
        "avg_snr":                round(avg_snr, 2),
        "snr_samples":            samples,
        "model": {
            "reference_nodes": ref_nodes,
            "r2":              round(r2, 3),
            "a":               round(a, 3),
            "b":               round(b, 3),
            "note":            "r2 > 0.5 indica modelo confiable; r2 < 0.3 indica alta variabilidad"
        }
    })


KNOWN_PORTNUMS = {
    "TEXT_MESSAGE_APP", "POSITION_APP", "NODEINFO_APP",
    "TELEMETRY_APP", "TRACEROUTE_APP", "NEIGHBORINFO_APP",
}

def _stats_since(period: str) -> int:
    if period not in ("day", "week", "month"):
        abort(400)
    if period == "day":
        today = datetime.date.today()
        return int(datetime.datetime.combine(today, datetime.time.min).timestamp())
    elif period == "week":
        return int(time.time()) - 7 * 86400
    else:
        return int(time.time()) - 30 * 86400

@app.get("/api/stats/traffic")
def get_traffic_stats():
    period = request.args.get("period", "day")
    since  = _stats_since(period)

    rows = _q("""
        SELECT channel_idx,
               COALESCE(is_encrypted, 0) AS is_encrypted,
               COALESCE(portnum, 'UNKNOWN') AS portnum,
               COUNT(*) AS cnt
        FROM channel_activity
        WHERE ts >= ?
        GROUP BY channel_idx, is_encrypted, portnum
    """, (since,))

    public     = {}   # portnum → count
    priv_known = {}   # portnum → count
    priv_enc   = 0

    for row in rows:
        cnt = row["cnt"]
        if row["channel_idx"] == 0:
            key = row["portnum"] if row["portnum"] in KNOWN_PORTNUMS else "OTHER"
            public[key] = public.get(key, 0) + cnt
        elif row["is_encrypted"]:
            priv_enc += cnt
        else:
            key = row["portnum"] if row["portnum"] in KNOWN_PORTNUMS else "OTHER"
            priv_known[key] = priv_known.get(key, 0) + cnt

    public_total      = sum(public.values())
    priv_known_total  = sum(priv_known.values())
    total             = public_total + priv_known_total + priv_enc

    def pct(n, base=None):
        base = base if base is not None else total
        return round(n / base * 100, 1) if base else 0.0

    return jsonify({
        "period":   period,
        "since_ts": since,
        "total":    total,
        "public": {
            "total":        public_total,
            "pct_of_total": pct(public_total),
            "by_type": {
                k: {"count": v, "pct": pct(v, public_total)}
                for k, v in sorted(public.items(), key=lambda x: -x[1])
            },
        },
        "other_mesh": {
            "total":        priv_known_total,
            "pct_of_total": pct(priv_known_total),
            "by_type": {
                k: {"count": v, "pct": pct(v, priv_known_total)}
                for k, v in sorted(priv_known.items(), key=lambda x: -x[1])
            },
            "by_channel": [{"name": r["name"], "count": r["cnt"]} for r in _q("""
                SELECT COALESCE(channel_name, 'Canal ' || channel_idx) AS name, COUNT(*) AS cnt
                FROM channel_activity
                WHERE ts >= ? AND channel_idx > 0 AND COALESCE(is_encrypted, 0) = 0
                GROUP BY name ORDER BY cnt DESC
            """, (since,))],
        },
        "private_encrypted": {
            "total":        priv_enc,
            "pct_of_total": pct(priv_enc),
        },
    })


@app.get("/api/stats/traffic/evolution")
def get_traffic_evolution():
    period = request.args.get("period", "week")
    since  = _stats_since(period)

    # label_expr is safe to interpolate: period is validated to an allowlist in _stats_since()
    label_expr = (
        "strftime('%H:00', ts, 'unixepoch', 'localtime')"
        if period == "day"
        else "date(ts, 'unixepoch', 'localtime')"
    )

    rows = _q(f"""
        SELECT {label_expr} AS label,
               channel_idx,
               COALESCE(is_encrypted, 0) AS is_encrypted,
               COUNT(*) AS cnt
        FROM channel_activity
        WHERE ts >= ?
        GROUP BY label, channel_idx, is_encrypted
        ORDER BY label ASC
    """, (since,))

    by_label: dict = {}
    for row in rows:
        lbl = row["label"]
        if lbl not in by_label:
            by_label[lbl] = {"label": lbl, "public": 0, "other_mesh": 0, "private_encrypted": 0}
        if row["channel_idx"] == 0:
            by_label[lbl]["public"] += row["cnt"]
        elif row["is_encrypted"]:
            by_label[lbl]["private_encrypted"] += row["cnt"]
        else:
            by_label[lbl]["other_mesh"] += row["cnt"]

    return jsonify({"points": list(by_label.values())})


@app.get("/api/stats/nodes")
def get_stats_nodes():
    period = request.args.get("period", "day")
    limit  = min(int(request.args.get("limit", 10)), 50)
    since  = _stats_since(period)

    def top_nodes(extra_where: str, min_count: int = 1):
        having = f"HAVING COUNT(*) >= {min_count}" if min_count > 1 else ""
        return _q(f"""
            SELECT ca.node_id,
                   COALESCE(ns.long_name, ns.short_name, ca.node_id) AS name,
                   COUNT(*) AS count
            FROM channel_activity ca
            LEFT JOIN node_stats ns ON ns.node_id = ca.node_id
            WHERE ca.ts >= ? {extra_where}
            GROUP BY ca.node_id
            {having}
            ORDER BY count DESC
            LIMIT ?
        """, (since, limit))

    return jsonify({
        "public":            top_nodes("AND ca.channel_idx = 0"),
        "other_mesh":        top_nodes("AND ca.channel_idx > 0 AND COALESCE(ca.is_encrypted,0) = 0"),
        "private_encrypted": top_nodes("AND ca.channel_idx > 0 AND COALESCE(ca.is_encrypted,0) = 1", min_count=2),
    })


@app.get("/api/stats/channel-util")
def get_channel_util():
    period = request.args.get("period", "day")

    day_date = None
    if period == "day":
        date_str = request.args.get("date")
        try:
            day_date = datetime.date.fromisoformat(date_str) if date_str else datetime.date.today()
        except ValueError:
            return jsonify({"error": "invalid date"}), 400
        # Argentina es UTC-3: medianoche local = 03:00 UTC
        since = calendar.timegm((day_date.year, day_date.month, day_date.day, 3, 0, 0, 0, 0, 0))
        until = since + 86400
    else:
        since = _stats_since(period)
        until = None

    label_expr = (
        "strftime('%H:00', ts, 'unixepoch', 'localtime')"
        if period == "day"
        else "date(ts, 'unixepoch', 'localtime')"
    )

    if until is not None:
        rows = _q(f"""
            SELECT {label_expr} AS label,
                   dm.node_id,
                   ROUND(AVG(dm.channel_util), 1) AS avg_util,
                   ROUND(AVG(dm.air_util_tx),  1) AS avg_air_tx
            FROM device_metrics dm
            WHERE dm.ts >= ? AND dm.ts < ? AND dm.channel_util IS NOT NULL
            GROUP BY label, dm.node_id
            ORDER BY MIN(dm.ts) ASC, dm.node_id
        """, (since, until))
    else:
        rows = _q(f"""
            SELECT {label_expr} AS label,
                   dm.node_id,
                   ROUND(AVG(dm.channel_util), 1) AS avg_util,
                   ROUND(AVG(dm.air_util_tx),  1) AS avg_air_tx
            FROM device_metrics dm
            WHERE dm.ts >= ? AND dm.channel_util IS NOT NULL
            GROUP BY label, dm.node_id
            ORDER BY MIN(dm.ts) ASC, dm.node_id
        """, (since,))

    if not rows:
        empty = {"period": period, "labels": [], "nodes": []}
        if day_date is not None:
            empty["date"] = str(day_date)
        return jsonify(empty)

    # Ordered unique labels
    labels = list(dict.fromkeys(r["label"] for r in rows))

    # Per-node series
    node_ids_ordered = list(dict.fromkeys(r["node_id"] for r in rows))
    by_node: dict = {nid: {"util": {}, "air_tx": {}} for nid in node_ids_ordered}
    for r in rows:
        by_node[r["node_id"]]["util"][r["label"]]   = r["avg_util"]
        by_node[r["node_id"]]["air_tx"][r["label"]] = r["avg_air_tx"]

    # Resolve names
    if node_ids_ordered:
        ph = ",".join("?" * len(node_ids_ordered))
        name_rows = _q(
            f"SELECT node_id, COALESCE(long_name, short_name, node_id) AS name FROM node_stats WHERE node_id IN ({ph})",
            node_ids_ordered,
        )
        names = {r["node_id"]: r["name"] for r in name_rows}
    else:
        names = {}

    nodes_out = [
        {
            "node_id": nid,
            "name": names.get(nid, nid),
            "util":   [by_node[nid]["util"].get(l)   for l in labels],
            "air_tx": [by_node[nid]["air_tx"].get(l) for l in labels],
        }
        for nid in node_ids_ordered
    ]

    result = {"period": period, "labels": labels, "nodes": nodes_out}
    if day_date is not None:
        result["date"] = str(day_date)
    return jsonify(result)


# Roles con color/label propios en el frontend; el resto cae en "OTHER" para
# no diluir el gráfico con roles de uso puntual (SENSOR, TAK, etc.)
KNOWN_ROLES = {"CLIENT", "CLIENT_MUTE", "ROUTER", "ROUTER_LATE", "REPEATER"}

@app.get("/api/stats/roles")
def get_role_stats():
    since_24h = int(time.time()) - 86400

    rows = _q("""
        SELECT node_id, short_name, long_name, role
        FROM node_stats
        WHERE last_seen_ts >= ?
    """, (since_24h,))

    # by_role trae, además del conteo, el listado de nodos de cada bucket
    # (nombre corto/largo y rol crudo) -- lo consume el click en una barra
    # del gráfico de roles del frontend para mostrar el detalle sin pedir
    # un segundo endpoint.
    by_role: dict = {}
    for row in rows:
        role = row["role"]
        key = "UNKNOWN" if role is None else (role if role in KNOWN_ROLES else "OTHER")
        bucket = by_role.setdefault(key, {"count": 0, "nodes": []})
        bucket["count"] += 1
        bucket["nodes"].append({
            "node_id":    row["node_id"],
            "short_name": row["short_name"],
            "long_name":  row["long_name"],
            "role":       role,
        })

    total = sum(b["count"] for b in by_role.values())

    def pct(n):
        return round(n / total * 100, 1) if total else 0.0

    for bucket in by_role.values():
        bucket["pct"] = pct(bucket["count"])
        bucket["nodes"].sort(key=lambda n: (n["long_name"] or n["short_name"] or n["node_id"] or "").lower())

    return jsonify({
        "since_ts":           since_24h,
        "total_active_nodes": total,
        "by_role": dict(sorted(by_role.items(), key=lambda x: -x[1]["count"])),
    })


# ─── Alertas (pestaña Alertas) ──────────────────────────────────────────────

@app.get("/api/alerts/smn")
def get_smn_alerts():
    try:
        # Mismo agrupado por partido, color y orden que usa el resumen
        # diario que se manda por LoRa a las 11 y 18hs (ver
        # weather_alert_service.get_grouped_alerts / bbs_system.py:
        # build_smn_messages_by_partido).
        partidos = weather_alert_service.get_grouped_alerts()
    except Exception:
        return jsonify({"partidos": [], "error": "no se pudo leer weather_alerts.sqlite"}), 200

    # Sistema de "Alertas y Advertencias" de SMN (pronostico por zona,
    # ver smn_warning_service.py) -- fuente separada del CAP, se fusiona
    # acá para que la webapp muestre ambas sin que el frontend sepa que
    # son dos sistemas distintos. Cobertura parcial a propósito (ver
    # WARNING_ZONES en ese módulo): solo Tormenta/Amarillo por ahora.
    try:
        by_partido = {p["partido"]: p for p in partidos}
        for partido, alerts in smn_warning_service.get_current_partido_alerts().items():
            for a in alerts:
                dayparts_txt = "/".join(a["dayparts"]) if a["dayparts"] else "hoy"
                entry = {
                    "title": "Tormentas",
                    "severity": "Moderate",
                    "severity_color": weather_alert_service.severity_to_color("Moderate"),
                    "severity_label": weather_alert_service.severity_to_label("Moderate"),
                    "icon": weather_alert_service.alert_icon("Tormentas"),
                    "window_text": f"hoy {dayparts_txt}",
                    "onset": None,
                    "expires": None,
                }
                if partido in by_partido:
                    by_partido[partido]["alerts"].append(entry)
                else:
                    new_group = {"partido": partido, "alerts": [entry]}
                    partidos.append(new_group)
                    by_partido[partido] = new_group
    except Exception:
        pass  # best-effort: si falla, la webapp sigue mostrando solo el CAP

    return jsonify({"partidos": partidos})


@app.get("/api/alerts/smn-corto-plazo")
def get_smn_corto_plazo():
    data = short_term_alert_scraper.get_current_items()
    return jsonify(data)


@app.get("/api/alerts/edes")
def get_edes_outages():
    try:
        outages = edes_scraper.get_latest_outages()
        scraped_at = edes_scraper.get_latest_scrape_ts()
        health = edes_scraper.get_scraper_health()
    except Exception:
        return jsonify({"outages": [], "scraped_at": None, "error": "no se pudo leer edes_outages.sqlite"}), 200
    return jsonify({"outages": outages, "scraped_at": scraped_at, "health": health})


@app.get("/api/alerts/firms")
def get_firms_events():
    try:
        events = firms_service.FirmsService().list_events()
    except Exception:
        return jsonify({"events": [], "error": "no se pudo leer firms.sqlite"}), 200
    active = [e for e in events if e.get("status") == "ACTIVE"]
    return jsonify({"events": active})


@app.get("/api/alerts/announcement")
def get_announcement():
    active = announcement.get_active_announcement()
    if not active:
        return jsonify({"active": None})
    return jsonify({"active": {"text": active["text"], "expires": active["expires"].isoformat()}})


@app.get("/api/alerts/tropocast")
def get_tropocast_forecast():
    try:
        locations = tropocast_service.TropocastService().all_latest_frames()
    except Exception:
        return jsonify({"locations": [], "error": "no se pudo leer tropocast.sqlite"}), 200
    return jsonify({"locations": locations})


@app.get("/api/alerts/public-channel")
def get_public_channel_feed():
    limit = min(int(request.args.get("limit", 50)), 200)
    messages = traffic_stats.get_recent_public_messages(limit=limit)
    now = int(time.time())
    for m in messages:
        m["mins_ago"] = round((now - m["ts"]) / 60) if m.get("ts") else None
    return jsonify({"messages": messages})


@app.get("/api/events/nodes")
def get_node_events():
    period = request.args.get("period", "week")
    since  = _stats_since(period)
    rows   = _q("""
        SELECT ts, node_id, short_name, long_name, event_type,
               hops, snr, heard_by, heard_by_short, heard_by_long
        FROM node_events
        WHERE ts >= ?
        ORDER BY ts DESC
    """, (since,))
    now = int(time.time())
    for r in rows:
        r["date"]           = time.strftime("%Y-%m-%d", time.localtime(r["ts"]))
        r["time"]           = time.strftime("%H:%M", time.localtime(r["ts"]))
        r["mins_ago"]       = round((now - r["ts"]) / 60)
        r["heard_by_name"]  = r["heard_by_long"] or r["heard_by_short"] or r["heard_by"]
        r["name"]           = r["long_name"] or r["short_name"] or r["node_id"]
    return jsonify({"events": rows, "period": period, "since_ts": since})


@app.get("/api/activity/localities")
def get_activity_localities():
    one_hour_ago = int(time.time()) - 3600
    nodes = _q("""
        SELECT node_id, short_name, long_name, partido, lat, lon, last_seen_ts
        FROM node_stats
        WHERE partido IS NOT NULL AND lat IS NOT NULL AND lon IS NOT NULL
        ORDER BY partido, last_seen_ts DESC
    """, ())

    env_rows = _q("""
        SELECT e.node_id,
               e.temperature, e.relative_humidity, e.barometric_pressure,
               e.gas_resistance, e.voltage, e.current, e.iaq, e.ts
        FROM environment_metrics e
        INNER JOIN (
            SELECT node_id, MAX(ts) AS max_ts
            FROM environment_metrics
            WHERE ts >= ?
            GROUP BY node_id
        ) latest ON e.node_id = latest.node_id AND e.ts = latest.max_ts
    """, (one_hour_ago,))
    env_map = {r["node_id"]: r for r in env_rows}

    partidos: dict = {}
    now = int(time.time())
    for node in nodes:
        p = node["partido"]
        if p not in partidos:
            partidos[p] = []
        env = env_map.get(node["node_id"])
        partidos[p].append({
            "node_id":      node["node_id"],
            "name":         node["long_name"] or node["short_name"] or node["node_id"],
            "last_seen_mins_ago": round((now - node["last_seen_ts"]) / 60) if node["last_seen_ts"] else None,
            "env": {
                "temperature":          env["temperature"],
                "relative_humidity":    env["relative_humidity"],
                "barometric_pressure":  env["barometric_pressure"],
                "gas_resistance":       env["gas_resistance"],
                "voltage":              env["voltage"],
                "current":              env["current"],
                "iaq":                  env["iaq"],
                "mins_ago":             round((now - env["ts"]) / 60) if env["ts"] else None,
            } if env else None,
        })

    result = [
        {"partido": p, "nodes": [n for n in ns if n["env"] is not None]}
        for p, ns in sorted(partidos.items())
    ]
    result = [r for r in result if r["nodes"]]
    return jsonify({"localities": result})


@app.get("/api/activity/alerts")
def get_activity_alerts():
    now      = int(time.time())
    since    = now - 86400
    since_4h = now - 4 * 3600

    rows = _q("""
        SELECT node_id, minute_ts
        FROM node_stats_minute
        WHERE minute_ts >= ? AND packets_total > 0
        ORDER BY node_id, minute_ts
    """, (since,))

    node_info = {r["node_id"]: r for r in _q(
        "SELECT node_id, short_name, long_name FROM node_stats", ()
    )}

    SLOT    = 1800
    N       = 48
    MIN_GAP = 8

    active_by_node: dict = {}
    for r in rows:
        slot = (r["minute_ts"] - since) // SLOT
        if 0 <= slot < N:
            active_by_node.setdefault(r["node_id"], set()).add(slot)

    alerts = []

    # ── Alertas de caída de nodo ─────────────────────────────────────────────
    for nid, active_set in active_by_node.items():
        slots = [s in active_set for s in range(N)]
        i = 0
        while i < N:
            if not slots[i]:
                j = i
                while j < N and not slots[j]:
                    j += 1
                gap_len = j - i
                if gap_len >= MIN_GAP and any(slots[:i]) and any(slots[j:]):
                    info   = node_info.get(nid, {})
                    name   = info.get("long_name") or info.get("short_name") or nid
                    ts_ini = since + i * SLOT
                    ts_fin = since + j * SLOT
                    alerts.append({
                        "alert_type": "gap",
                        "node_id":    nid,
                        "name":       name,
                        "gap_start":  time.strftime("%H:%M", time.localtime(ts_ini)),
                        "gap_end":    time.strftime("%H:%M", time.localtime(ts_fin)),
                        "gap_start_ts": ts_ini,
                        "gap_end_ts":   ts_fin,
                        "duration_h": round(gap_len * 0.5, 1),
                        "severity":   1,
                    })
                i = j
            else:
                i += 1

    # ── Alertas de batería ───────────────────────────────────────────────────
    batt_rows = _q("""
        SELECT node_id, battery_level, ts
        FROM device_metrics
        WHERE battery_level IS NOT NULL AND ts >= ?
        ORDER BY node_id, ts
    """, (since_4h,))

    batt_by_node: dict = {}
    for r in batt_rows:
        batt_by_node.setdefault(r["node_id"], []).append((r["ts"], r["battery_level"]))

    added_battery_alert: set = set()
    for nid, readings in batt_by_node.items():
        if len(readings) < 2:
            continue
        info    = node_info.get(nid, {})
        name    = info.get("long_name") or info.get("short_name") or nid
        latest  = readings[-1][1]
        first   = readings[0][1]
        drop    = first - latest

        if latest < 20 and nid not in added_battery_alert:
            alerts.append({
                "alert_type":     "battery_critical",
                "node_id":        nid,
                "name":           name,
                "battery_level":  latest,
                "drop":           int(drop) if drop > 0 else 0,
                "gap_start":      time.strftime("%H:%M", time.localtime(readings[0][0])),
                "gap_end":        time.strftime("%H:%M", time.localtime(readings[-1][0])),
                "gap_start_ts":   readings[0][0],
                "gap_end_ts":     readings[-1][0],
                "duration_h":     round((readings[-1][0] - readings[0][0]) / 3600, 1),
                "severity":       3,
            })
            added_battery_alert.add(nid)

        elif drop >= 20 and nid not in added_battery_alert:
            alerts.append({
                "alert_type":     "battery_drop",
                "node_id":        nid,
                "name":           name,
                "battery_level":  latest,
                "drop":           int(drop),
                "gap_start":      time.strftime("%H:%M", time.localtime(readings[0][0])),
                "gap_end":        time.strftime("%H:%M", time.localtime(readings[-1][0])),
                "gap_start_ts":   readings[0][0],
                "gap_end_ts":     readings[-1][0],
                "duration_h":     round((readings[-1][0] - readings[0][0]) / 3600, 1),
                "severity":       2,
            })
            added_battery_alert.add(nid)

    alerts.sort(key=lambda a: (a["severity"], a.get("drop", 0) or a.get("duration_h", 0)), reverse=True)
    return jsonify({"alerts": alerts, "since_ts": since, "checked_at": now})


@app.get("/api/energy/day")
def get_energy_day():
    date_str = request.args.get("date")
    try:
        d = datetime.date.fromisoformat(date_str) if date_str else datetime.date.today()
    except ValueError:
        return jsonify({"error": "invalid date"}), 400

    day_start = calendar.timegm((d.year, d.month, d.day, 3, 0, 0, 0, 0, 0))
    day_end   = day_start + 86400

    rows = _q("""
        SELECT dm.node_id, dm.ts, dm.battery_level, dm.voltage,
               COALESCE(ns.long_name, ns.short_name, dm.node_id) AS name
        FROM device_metrics dm
        LEFT JOIN node_stats ns ON ns.node_id = dm.node_id
        WHERE dm.ts >= ? AND dm.ts < ? AND dm.battery_level IS NOT NULL
        ORDER BY dm.node_id, dm.ts
    """, (day_start, day_end))

    nodes: dict = {}
    for r in rows:
        nid = r["node_id"]
        if nid not in nodes:
            nodes[nid] = {"node_id": nid, "name": r["name"], "readings": []}
        nodes[nid]["readings"].append({
            "ts": r["ts"],
            "b":  r["battery_level"],
            "v":  round(r["voltage"], 2) if r["voltage"] else None,
        })

    result = []
    for n in nodes.values():
        levels = [r["b"] for r in n["readings"]]
        max_b  = max(levels)
        latest = levels[-1]
        result.append({
            "node_id":        n["node_id"],
            "name":           n["name"],
            "readings":       n["readings"],
            "latest_battery": latest,
            "max_battery":    max_b,
            "drop":           max_b - latest,
        })

    return jsonify({"date": d.isoformat(), "day_start": day_start, "day_end": day_end, "nodes": result})


@app.get("/api/activity/heatmap")
def get_activity_heatmap():
    date_str = request.args.get("date")
    try:
        d = datetime.date.fromisoformat(date_str) if date_str else datetime.date.today()
    except ValueError:
        return jsonify({"error": "invalid date"}), 400

    # Argentina is UTC-3: local midnight = 03:00 UTC
    day_start = calendar.timegm((d.year, d.month, d.day, 3, 0, 0, 0, 0, 0))
    day_end   = day_start + 86400

    nodes = _q("""
        SELECT node_id, short_name, long_name
        FROM node_stats
        ORDER BY last_seen_ts DESC
    """, ())

    rows = _q("""
        SELECT node_id, minute_ts AS ts
        FROM node_stats_minute
        WHERE minute_ts >= ? AND minute_ts < ? AND packets_total > 0
        UNION
        SELECT node_id, ts
        FROM device_metrics
        WHERE ts >= ? AND ts < ?
    """, (day_start, day_end, day_start, day_end))

    active: dict = {}
    for r in rows:
        nid  = r["node_id"]
        slot = (r["ts"] - day_start) // 1800  # 1800s = 30 min
        if 0 <= slot < 48:
            active.setdefault(nid, set()).add(slot)

    result = []
    for node in nodes:
        nid  = node["node_id"]
        name = node["long_name"] or node["short_name"] or nid
        node_slots = active.get(nid, set())
        result.append({
            "node_id": nid,
            "name":    name,
            "slots":   [s in node_slots for s in range(48)],
        })

    return jsonify({"date": str(d), "nodes": result})


FRONTEND_DIST = "/home/daniel/bbs/meshsentinel/frontend/dist"


def _period_date_expr_and_since(period: str):
    """Expresión SQL de agrupamiento + timestamp de corte para no escanear todo el historial.
    'yearly' no lleva tope: agrupa en pocos buckets igual, no vale la pena recortarlo."""
    now = int(time.time())
    if period == "monthly":
        return "strftime('%Y-%m', ts, 'unixepoch', '-3 hours')", now - 365 * 86400
    elif period == "yearly":
        return "strftime('%Y', ts, 'unixepoch', '-3 hours')", 0
    else:
        return "date(ts, 'unixepoch', '-3 hours')", now - 10 * 86400


@app.get("/api/admin/visits")
def admin_visits():
    period = request.args.get("period", "daily")
    date_expr, since = _period_date_expr_and_since(period)

    rows = _q(f"""
        SELECT
            {date_expr}      AS period,
            ip,
            COUNT(*)         AS visits,
            MIN(ua)          AS ua,
            MIN(ts)          AS first_ts,
            MAX(ts)          AS last_ts
        FROM visit_log
        WHERE ts >= ?
        GROUP BY period, ip
        ORDER BY period DESC, visits DESC
    """, (since,))
    country_map = {r["ip"]: _get_country(r["ip"]) for r in {r["ip"]: r for r in rows}.values()}
    for r in rows:
        r["country"] = country_map[r["ip"]]
    return jsonify({"rows": rows})


@app.post("/api/admin/game")
def admin_game_log():
    forwarded = request.headers.get("X-Forwarded-For", "")
    ip = forwarded.split(",")[0].strip() if forwarded else (request.remote_addr or "")
    con = _con()
    con.execute("INSERT INTO game_log(ts, ip) VALUES(?,?)", (int(time.time()), ip))
    con.commit()
    con.close()
    return jsonify({"ok": True})


@app.get("/api/admin/games")
def admin_games():
    period = request.args.get("period", "daily")
    date_expr, since = _period_date_expr_and_since(period)

    rows = _q(f"""
        SELECT
            {date_expr}  AS period,
            ip,
            COUNT(*)     AS games,
            MIN(ts)      AS first_ts,
            MAX(ts)      AS last_ts
        FROM game_log
        WHERE ts >= ?
        GROUP BY period, ip
        ORDER BY period DESC, games DESC
    """, (since,))
    country_map = {r["ip"]: _get_country(r["ip"]) for r in {r["ip"]: r for r in rows}.values()}
    for r in rows:
        r["country"] = country_map[r["ip"]]
    return jsonify({"rows": rows})


@app.post("/api/admin/contact-click")
def admin_contact_click_log():
    kind = request.args.get("kind", "")
    if kind not in ("info", "linkedin"):
        return jsonify({"ok": False}), 400
    forwarded = request.headers.get("X-Forwarded-For", "")
    ip = forwarded.split(",")[0].strip() if forwarded else (request.remote_addr or "")
    con = _con()
    con.execute("INSERT INTO contact_click_log(ts, ip, kind) VALUES(?,?,?)", (int(time.time()), ip, kind))
    con.commit()
    con.close()
    return jsonify({"ok": True})


@app.get("/api/admin/contact-clicks")
def admin_contact_clicks():
    period = request.args.get("period", "daily")
    date_expr, since = _period_date_expr_and_since(period)

    rows = _q(f"""
        SELECT
            {date_expr}  AS period,
            ip,
            kind,
            COUNT(*)     AS clicks,
            MIN(ts)      AS first_ts,
            MAX(ts)      AS last_ts
        FROM contact_click_log
        WHERE ts >= ?
        GROUP BY period, ip, kind
        ORDER BY period DESC, clicks DESC
    """, (since,))
    country_map = {r["ip"]: _get_country(r["ip"]) for r in {r["ip"]: r for r in rows}.values()}
    for r in rows:
        r["country"] = country_map[r["ip"]]
    return jsonify({"rows": rows})


@app.get("/")
def serve_index():
    _log_visit()
    return send_from_directory(FRONTEND_DIST, "landing.html")

@app.get("/assets/<path:path>")
def serve_assets(path):
    return send_from_directory(f"{FRONTEND_DIST}/assets", path)

@app.get("/favicon.png")
def serve_favicon_png():
    return send_from_directory(FRONTEND_DIST, "favicon.png")

@app.get("/favicon.ico")
def serve_favicon_ico():
    return send_from_directory(FRONTEND_DIST, "favicon.ico")

@app.get("/robots.txt")
def serve_robots():
    return send_from_directory(FRONTEND_DIST, "robots.txt")

@app.get("/sitemap.xml")
def serve_sitemap():
    return send_from_directory(FRONTEND_DIST, "sitemap.xml")


@app.get("/<path:path>")
def serve_spa(path):
    if path.startswith("api/"):
        abort(404)
    if os.path.isfile(os.path.join(FRONTEND_DIST, path)):
        return send_from_directory(FRONTEND_DIST, path)
    return send_from_directory(FRONTEND_DIST, "index.html")

@app.errorhandler(404)
def not_found(e):
    return jsonify({"error": str(e)}), 404


if __name__ == "__main__":
    # Solo loopback: cloudflared es la única puerta de entrada real (le pega
    # local). Con 0.0.0.0 cualquiera en la LAN -- o desde afuera si hay
    # port-forwarding en el router -- se saltea todas las reglas de bloqueo
    # de bots configuradas en Cloudflare, que solo aplican al tráfico que
    # pasa por el proxy.
    app.run(host="127.0.0.1", port=8080, debug=False)
