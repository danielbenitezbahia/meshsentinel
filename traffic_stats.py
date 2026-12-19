import json
import math
import os
import sqlite3
import time
from typing import Optional

DB_PATH = "traffic_stats.sqlite"
# Apaga la captura de mesh_live_events (mapa en vivo /mesh/live, experimental)
# sin necesitar redeploy de interface.py -- solo cambiar esto y reiniciar
# meshboard. No afecta ninguna otra tabla ni comportamiento del BBS.
LIVE_CAPTURE_ENABLED = True
_WEATHER_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "brandsen_weather.json")

# ── Point-in-polygon para partidos ──────────────────────────────────────────
_PARTIDOS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "partidos.geojson")
_partidos_features: list = []

def _load_partidos():
    global _partidos_features
    try:
        with open(_PARTIDOS_PATH) as f:
            _partidos_features = json.load(f)["features"]
    except Exception:
        _partidos_features = []

_load_partidos()

def _ray_cast(lon: float, lat: float, ring: list) -> bool:
    n = len(ring)
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > lat) != (yj > lat)) and (lon < (xj - xi) * (lat - yi) / (yj - yi) + xi):
            inside = not inside
        j = i
    return inside

def get_partido_for_coords(lat: float, lon: float) -> Optional[str]:
    for feat in _partidos_features:
        geom = feat["geometry"]
        coords = geom["coordinates"]
        if geom["type"] == "Polygon":
            if _ray_cast(lon, lat, coords[0]):
                return feat["properties"]["nombre"]
        elif geom["type"] == "MultiPolygon":
            if any(_ray_cast(lon, lat, poly[0]) for poly in coords):
                return feat["properties"]["nombre"]
    return None


def _now() -> int:
    return int(time.time())


def _minute(ts: int) -> int:
    return ts - (ts % 60)


def init_db():
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    # Mejor concurrencia y performance para escritura frecuente
    cur.execute("PRAGMA journal_mode=WAL;")
    cur.execute("PRAGMA synchronous=NORMAL;")

    # Stats acumuladas por nodo (incluye nombres)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS node_stats (
      node_id TEXT PRIMARY KEY,
      short_name TEXT,
      long_name TEXT,

      first_seen_ts INTEGER NOT NULL,
      last_seen_ts INTEGER NOT NULL,

      packets_total INTEGER NOT NULL DEFAULT 0,
      text_packets INTEGER NOT NULL DEFAULT 0,
      dm_packets INTEGER NOT NULL DEFAULT 0,
      broadcast_packets INTEGER NOT NULL DEFAULT 0,

      bytes_text_total INTEGER NOT NULL DEFAULT 0,
      errors_total INTEGER NOT NULL DEFAULT 0
    )
    """)

    # Serie temporal agregada por minuto (rate/peaks)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS node_stats_minute (
      node_id TEXT NOT NULL,
      minute_ts INTEGER NOT NULL,

      packets_total INTEGER NOT NULL DEFAULT 0,
      text_packets INTEGER NOT NULL DEFAULT 0,
      dm_packets INTEGER NOT NULL DEFAULT 0,
      broadcast_packets INTEGER NOT NULL DEFAULT 0,
      bytes_text_total INTEGER NOT NULL DEFAULT 0,

      PRIMARY KEY (node_id, minute_ts)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS node_neighbors (
      reporter        TEXT    NOT NULL,
      neighbor        TEXT    NOT NULL,
      snr             REAL,
      snr_reverse     REAL,
      times_seen      INTEGER NOT NULL DEFAULT 1,
      first_seen_ts   INTEGER NOT NULL,
      last_updated_ts INTEGER NOT NULL,
      PRIMARY KEY (reporter, neighbor)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS environment_metrics (
      node_id             TEXT    NOT NULL,
      ts                  INTEGER NOT NULL,
      temperature         REAL,
      relative_humidity   REAL,
      barometric_pressure REAL,
      gas_resistance      REAL,
      voltage             REAL,
      current             REAL,
      iaq                 INTEGER,
      PRIMARY KEY (node_id, ts)
    )
    """)
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_envmet_node_ts ON environment_metrics(node_id, ts DESC)"
    )

    # Columnas opcionales en node_stats (migración segura)
    for col, typedef in [
        ("hops_from_bbs", "INTEGER"), ("snr_from_bbs", "REAL"),
        ("lat", "REAL"), ("lon", "REAL"),
        ("altitude", "INTEGER"), ("position_ts", "INTEGER"),
        ("partido", "TEXT"),
        ("status_message", "TEXT"),
        ("altitude_override", "REAL"),  # altura manual para el mapa 3D (pisa relieve/GPS)
        ("role", "TEXT"),  # CLIENT, ROUTER, etc. -- NULL hasta el primer barrido del NodeDB
    ]:
        try:
            cur.execute(f"ALTER TABLE node_stats ADD COLUMN {col} {typedef}")
        except Exception:
            pass  # ya existe

    # Backfill partido para nodos que ya tienen lat/lon pero no tienen partido
    cur.execute("SELECT node_id, lat, lon FROM node_stats WHERE partido IS NULL AND lat IS NOT NULL AND lon IS NOT NULL")
    for nid, lat, lon in cur.fetchall():
        partido = get_partido_for_coords(lat, lon)
        if partido:
            cur.execute("UPDATE node_stats SET partido = ? WHERE node_id = ?", (partido, nid))

    cur.execute("""
    CREATE TABLE IF NOT EXISTS device_metrics (
      node_id           TEXT    NOT NULL,
      ts                INTEGER NOT NULL,
      channel_util      REAL,
      air_util_tx       REAL,
      battery_level     INTEGER,
      voltage           REAL,
      uptime_seconds    INTEGER,
      PRIMARY KEY (node_id, ts)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS channel_activity (
      id          INTEGER PRIMARY KEY AUTOINCREMENT,
      ts          INTEGER NOT NULL,
      channel_idx INTEGER NOT NULL DEFAULT 0,
      node_id     TEXT    NOT NULL,
      portnum     TEXT,
      text_len    INTEGER NOT NULL DEFAULT 0,
      channel_name TEXT
    )
    """)
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_chanact_idx_ts ON channel_activity(channel_idx, ts DESC)"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_chanact_ts ON channel_activity(ts DESC)"
    )
    for col, typedef in [("channel_name", "TEXT"), ("is_encrypted", "INTEGER"), ("rx_snr", "REAL")]:
        try:
            cur.execute(f"ALTER TABLE channel_activity ADD COLUMN {col} {typedef}")
        except Exception:
            pass
    cur.execute("""
    CREATE TABLE IF NOT EXISTS channel_names (
      channel_idx INTEGER PRIMARY KEY,
      name        TEXT    NOT NULL,
      updated_ts  INTEGER NOT NULL
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS public_channel_messages (
      id         INTEGER PRIMARY KEY AUTOINCREMENT,
      node_id    TEXT    NOT NULL,
      short_name TEXT,
      long_name  TEXT,
      text       TEXT    NOT NULL,
      ts         INTEGER NOT NULL
    )
    """)
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_public_channel_messages_ts ON public_channel_messages(ts DESC)"
    )

    # Reacciones (tapbacks) al canal público -- separado de
    # public_channel_messages a propósito: una reacción no es un mensaje,
    # es metadata que se cuelga de uno (target_packet_id = decoded.replyId
    # del paquete de reacción = packet_id del mensaje original). Si el
    # mensaje original no está guardado (fuera de ventana, o de antes de
    # este cambio), la reacción queda huérfana y get_recent_public_messages
    # simplemente no la adjunta a nada -- no se muestra.
    cur.execute("""
    CREATE TABLE IF NOT EXISTS public_channel_reactions (
      id                INTEGER PRIMARY KEY AUTOINCREMENT,
      target_packet_id  INTEGER NOT NULL,
      emoji             TEXT    NOT NULL,
      node_id           TEXT    NOT NULL,
      short_name        TEXT,
      long_name         TEXT,
      ts                INTEGER NOT NULL
    )
    """)
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_public_channel_reactions_target "
        "ON public_channel_reactions(target_packet_id)"
    )

    for col, typedef in [("packet_id", "INTEGER")]:
        try:
            cur.execute(f"ALTER TABLE public_channel_messages ADD COLUMN {col} {typedef}")
        except Exception:
            pass  # ya existe

    cur.execute("""
    CREATE TABLE IF NOT EXISTS node_track (
      id         INTEGER PRIMARY KEY AUTOINCREMENT,
      node_id    TEXT    NOT NULL,
      short_name TEXT,
      long_name  TEXT,
      lat        REAL    NOT NULL,
      lon        REAL    NOT NULL,
      altitude   INTEGER,
      speed      REAL,
      heading    INTEGER,
      ts         INTEGER NOT NULL
    )
    """)
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_node_track_node_ts ON node_track(node_id, ts DESC)"
    )

    cur.execute("""
    CREATE TABLE IF NOT EXISTS traceroute_paths (
      id      INTEGER PRIMARY KEY AUTOINCREMENT,
      target  TEXT    NOT NULL,
      path    TEXT    NOT NULL,
      ts      INTEGER NOT NULL
    )
    """)
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_tr_paths_target_ts ON traceroute_paths(target, ts DESC)"
    )

    cur.execute("""
    CREATE TABLE IF NOT EXISTS node_events (
      id             INTEGER PRIMARY KEY AUTOINCREMENT,
      ts             INTEGER NOT NULL,
      node_id        TEXT    NOT NULL,
      short_name     TEXT,
      long_name      TEXT,
      event_type     TEXT    NOT NULL DEFAULT 'new_node',
      hops           INTEGER,
      snr            REAL,
      heard_by       TEXT,
      heard_by_short TEXT,
      heard_by_long  TEXT
    )
    """)
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_node_events_ts ON node_events(ts DESC)"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_node_events_node ON node_events(node_id)"
    )

    # Mapa en vivo (/mesh/live, experimental) -- un registro por cada
    # recepción cruda del hook _patched en interface.py, SIN deduplicar por
    # packet_id a propósito (una misma transmisión puede llegarle al BBS más
    # de una vez por rutas distintas con ruteo por inundación; cada
    # recepción es una observación real de propagación). Nunca guarda
    # contenido de mensajes, solo metadata. Retención corta y propia, ver
    # prune_live_events() -- separada de cleanup_old_data() a propósito.
    cur.execute("""
    CREATE TABLE IF NOT EXISTS mesh_live_events (
      id               INTEGER PRIMARY KEY AUTOINCREMENT,
      ts               INTEGER NOT NULL,
      node_id          TEXT    NOT NULL,
      portnum          TEXT    NOT NULL,
      channel_idx      INTEGER NOT NULL DEFAULT 0,
      channel_name     TEXT,
      is_encrypted     INTEGER NOT NULL DEFAULT 0,
      is_broadcast     INTEGER NOT NULL DEFAULT 0,
      to_id            TEXT,
      rx_snr           REAL,
      rx_rssi          REAL,
      hop_start        INTEGER,
      hop_limit        INTEGER,
      hops_consumed    INTEGER,
      relay_node_hint  TEXT,
      packet_id        INTEGER,
      via_mqtt         INTEGER NOT NULL DEFAULT 0
    )
    """)
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_mesh_live_events_ts ON mesh_live_events(ts DESC)"
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_mesh_live_events_node_ts ON mesh_live_events(node_id, ts DESC)"
    )

    for col, typedef in [("relay_node", "TEXT"), ("rx_snr", "REAL"), ("hop_count", "INTEGER")]:
        try:
            cur.execute(f"ALTER TABLE node_track ADD COLUMN {col} {typedef}")
        except Exception:
            pass  # ya existe

    # Marcas de envíos programados ya despachados (broadcasts SMN, Sentinel Log, etc.)
    # Persistido para que un restart del proceso no vuelva a disparar el mismo slot.
    cur.execute("""
    CREATE TABLE IF NOT EXISTS scheduled_broadcasts_sent (
      slot_key TEXT PRIMARY KEY,
      sent_at  INTEGER NOT NULL
    )
    """)

    con.commit()
    con.close()


def broadcast_already_sent(slot_key: str) -> bool:
    con = sqlite3.connect(DB_PATH)
    row = con.execute(
        "SELECT 1 FROM scheduled_broadcasts_sent WHERE slot_key = ?", (slot_key,)
    ).fetchone()
    con.close()
    return row is not None


def mark_broadcast_sent(slot_key: str):
    con = sqlite3.connect(DB_PATH)
    con.execute(
        "INSERT OR IGNORE INTO scheduled_broadcasts_sent (slot_key, sent_at) VALUES (?, ?)",
        (slot_key, _now()),
    )
    con.commit()
    con.close()


def record_neighbors(reporter_id: str, neighbors: list):
    """
    Guarda la lista de vecinos reportada por un nodo via NEIGHBORINFO_APP.
    neighbors: [{"node_id": "!abc", "snr": 8.5}, ...]
    """
    ts = _now()
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    for n in neighbors:
        nid = n.get("node_id") or n.get("nodeId")
        snr = n.get("snr")
        if not nid:
            continue
        cur.execute("""
        INSERT INTO node_neighbors (reporter, neighbor, snr, first_seen_ts, last_updated_ts, times_seen)
        VALUES (?, ?, ?, ?, ?, 1)
        ON CONFLICT(reporter, neighbor) DO UPDATE SET
            snr             = excluded.snr,
            last_updated_ts = excluded.last_updated_ts,
            times_seen      = node_neighbors.times_seen + 1
        """, (reporter_id, nid, snr, ts, ts))
        # Actualizar snr_reverse en la dirección opuesta si existe
        cur.execute("""
        UPDATE node_neighbors SET snr_reverse = ?
        WHERE reporter = ? AND neighbor = ?
        """, (snr, nid, reporter_id))
    con.commit()
    con.close()


def _reachable_from(own_node_id: str) -> set:
    """BFS sobre node_neighbors, tratando cada arista como no dirigida (si A
    reportó a B como vecino, hay un enlace RF real entre los dos, lo haya
    reportado B o no) -- devuelve el set de node_ids alcanzables desde el
    nodo propio del BBS siguiendo esas aristas."""
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("SELECT reporter, neighbor FROM node_neighbors")
    edges = cur.fetchall()
    con.close()

    adjacency: dict = {}
    for a, b in edges:
        adjacency.setdefault(a, set()).add(b)
        adjacency.setdefault(b, set()).add(a)

    reachable = {own_node_id}
    pending = [own_node_id]
    while pending:
        current = pending.pop()
        for neighbor in adjacency.get(current, ()):
            if neighbor not in reachable:
                reachable.add(neighbor)
                pending.append(neighbor)
    return reachable


def is_isolated_from_bbs(node_id: str, own_node_id: str) -> bool:
    """True si no hay NINGÚN camino de aristas (directo o a través de otros
    nodos) que conecte a node_id de vuelta al nodo propio del BBS -- incluye
    tanto el caso de un nodo sin ninguna arista como el de una isla separada
    del resto de la mesh (ej: A-B conectados entre sí pero sin ningún otro
    borde hacia el resto)."""
    return node_id not in _reachable_from(own_node_id)


def get_isolated_nodes(own_node_id: str, active_within_seconds: int = 6 * 3600) -> list:
    """Nodos vistos dentro de la ventana (por defecto 6hs, igual que el corte
    de visibilidad del mapa) que están aislados del BBS -- ver
    is_isolated_from_bbs. Candidatos a un traceroute ocasional para
    completarles una conexión de vuelta a la mesh (ver _sweep_orphan_nodes en
    interface.py)."""
    cutoff = _now() - active_within_seconds
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("SELECT node_id FROM node_stats WHERE last_seen_ts >= ?", (cutoff,))
    active_nodes = [r[0] for r in cur.fetchall()]
    con.close()

    reachable = _reachable_from(own_node_id)
    return [n for n in active_nodes if n not in reachable]


def record_node_event(
    node_id: str,
    short_name: Optional[str],
    long_name: Optional[str],
    event_type: str = "new_node",
    hops: Optional[int] = None,
    snr: Optional[float] = None,
    heard_by: Optional[str] = None,
    heard_by_short: Optional[str] = None,
    heard_by_long: Optional[str] = None,
):
    ts = _now()
    con = sqlite3.connect(DB_PATH)
    con.execute("""
        INSERT INTO node_events
          (ts, node_id, short_name, long_name, event_type, hops, snr,
           heard_by, heard_by_short, heard_by_long)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (ts, node_id, short_name, long_name, event_type,
          hops, snr, heard_by, heard_by_short, heard_by_long))
    con.commit()
    con.close()


def update_node_event_heard_by(
    node_id: str,
    heard_by: str,
    heard_by_short: Optional[str] = None,
    heard_by_long: Optional[str] = None,
    max_age_seconds: int = 1800,
) -> bool:
    """Actualiza heard_by en el evento new_node más reciente del nodo, si es reciente."""
    cutoff = _now() - max_age_seconds
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("""
        SELECT rowid FROM node_events
        WHERE node_id = ? AND event_type = 'new_node' AND ts >= ?
        ORDER BY ts DESC LIMIT 1
    """, (node_id, cutoff))
    row = cur.fetchone()
    if not row:
        con.close()
        return False
    cur.execute("""
        UPDATE node_events SET heard_by=?, heard_by_short=?, heard_by_long=?
        WHERE rowid=?
    """, (heard_by, heard_by_short, heard_by_long, row[0]))
    con.commit()
    con.close()
    return True


def update_node_hop_info(node_id: str, hops_from_bbs: Optional[int], snr_from_bbs: Optional[float]):
    """Actualiza hops y SNR desde el BBS hacia un nodo (perspectiva del BBS)."""
    ts = _now()
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("""
    INSERT INTO node_stats (node_id, first_seen_ts, last_seen_ts, hops_from_bbs, snr_from_bbs)
    VALUES (?, ?, ?, ?, ?)
    ON CONFLICT(node_id) DO UPDATE SET
        hops_from_bbs = excluded.hops_from_bbs,
        snr_from_bbs  = excluded.snr_from_bbs,
        last_seen_ts  = excluded.last_seen_ts
    """, (node_id, ts, ts, hops_from_bbs, snr_from_bbs))
    con.commit()
    con.close()


def update_node_role(node_id: str, role: str) -> None:
    """Actualiza el rol Meshtastic del nodo (CLIENT, ROUTER, etc.).

    No toca last_seen_ts: a diferencia de update_node_hop_info, esto se llama
    sobre todo desde el barrido periódico del NodeDB que ya tiene el SDK
    cacheado (ver _sweep_node_roles en interface.py), no necesariamente
    porque se acaba de escuchar un paquete de este nodo.
    """
    ts = _now()
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("""
    INSERT INTO node_stats (node_id, first_seen_ts, last_seen_ts, role)
    VALUES (?, ?, ?, ?)
    ON CONFLICT(node_id) DO UPDATE SET
        role = excluded.role
    """, (node_id, ts, ts, role))
    con.commit()
    con.close()


def record_device_metrics(
    node_id: str,
    channel_util: Optional[float],
    air_util_tx: Optional[float],
    battery_level: Optional[int],
    voltage: Optional[float],
    uptime_seconds: Optional[int],
):
    ts = _now()
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("""
    INSERT OR REPLACE INTO device_metrics
      (node_id, ts, channel_util, air_util_tx, battery_level, voltage, uptime_seconds)
    VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (node_id, ts, channel_util, air_util_tx, battery_level, voltage, uptime_seconds))
    con.commit()
    con.close()


def record_packet(
    sender_id: str,
    short_name: Optional[str],
    long_name: Optional[str],
    is_text: bool,
    is_dm: bool,
    is_broadcast: bool,
    text_len: int
):
    ts = _now()
    m = _minute(ts)

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    # Upsert stats acumuladas
    cur.execute("""
    INSERT INTO node_stats(
      node_id, short_name, long_name,
      first_seen_ts, last_seen_ts,
      packets_total, text_packets, dm_packets, broadcast_packets,
      bytes_text_total, errors_total
    )
    VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?, 0)
    ON CONFLICT(node_id) DO UPDATE SET
      last_seen_ts=excluded.last_seen_ts,
      packets_total=node_stats.packets_total+1,
      text_packets=node_stats.text_packets+excluded.text_packets,
      dm_packets=node_stats.dm_packets+excluded.dm_packets,
      broadcast_packets=node_stats.broadcast_packets+excluded.broadcast_packets,
      bytes_text_total=node_stats.bytes_text_total+excluded.bytes_text_total,
      short_name=COALESCE(excluded.short_name, node_stats.short_name),
      long_name=COALESCE(excluded.long_name, node_stats.long_name)
    """, (
        sender_id,
        short_name,
        long_name,
        ts,
        ts,
        1 if is_text else 0,
        1 if is_dm else 0,
        1 if is_broadcast else 0,
        text_len if is_text else 0
    ))

    # Upsert por minuto
    cur.execute("""
    INSERT INTO node_stats_minute(
      node_id, minute_ts,
      packets_total, text_packets, dm_packets, broadcast_packets, bytes_text_total
    )
    VALUES (?, ?, 1, ?, ?, ?, ?)
    ON CONFLICT(node_id, minute_ts) DO UPDATE SET
      packets_total=node_stats_minute.packets_total+1,
      text_packets=node_stats_minute.text_packets+excluded.text_packets,
      dm_packets=node_stats_minute.dm_packets+excluded.dm_packets,
      broadcast_packets=node_stats_minute.broadcast_packets+excluded.broadcast_packets,
      bytes_text_total=node_stats_minute.bytes_text_total+excluded.bytes_text_total
    """, (
        sender_id,
        m,
        1 if is_text else 0,
        1 if is_dm else 0,
        1 if is_broadcast else 0,
        text_len if is_text else 0
    ))

    con.commit()
    con.close()


def record_channel_packet(channel_idx: int, node_id: str, portnum: str,
                          text_len: int = 0, channel_name: str = "",
                          is_encrypted: int = 0, rx_snr: Optional[float] = None):
    ts = _now()
    con = sqlite3.connect(DB_PATH)
    con.execute(
        "INSERT INTO channel_activity (ts, channel_idx, node_id, portnum, text_len, channel_name, is_encrypted, rx_snr)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (ts, channel_idx, node_id, portnum, text_len, channel_name or None, is_encrypted, rx_snr),
    )
    if channel_name:
        con.execute(
            "INSERT INTO channel_names (channel_idx, name, updated_ts) VALUES (?,?,?)"
            " ON CONFLICT(channel_idx) DO UPDATE SET name=excluded.name, updated_ts=excluded.updated_ts",
            (channel_idx, channel_name, ts),
        )
    con.commit()
    con.close()


def record_live_event(channel_idx: int, node_id: str, portnum: str,
                       channel_name: str = "", is_encrypted: int = 0,
                       rx_snr: Optional[float] = None, *,
                       rx_rssi: Optional[float] = None,
                       hop_start: Optional[int] = None,
                       hop_limit: Optional[int] = None,
                       hops_consumed: Optional[int] = None,
                       to_id: Optional[str] = None,
                       is_broadcast: int = 0,
                       relay_node_hint: Optional[str] = None,
                       packet_id: Optional[int] = None,
                       via_mqtt: int = 0):
    """Para el mapa en vivo (/mesh/live, experimental) -- ver mesh_live_events
    en init_db(). Se llama desde el mismo hook que record_channel_packet
    (interface.py: _patched), sin deduplicar por packet_id a propósito."""
    if not LIVE_CAPTURE_ENABLED:
        return
    ts = _now()
    con = sqlite3.connect(DB_PATH)
    con.execute(
        "INSERT INTO mesh_live_events"
        " (ts, node_id, portnum, channel_idx, channel_name, is_encrypted, is_broadcast,"
        "  to_id, rx_snr, rx_rssi, hop_start, hop_limit, hops_consumed,"
        "  relay_node_hint, packet_id, via_mqtt)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (ts, node_id, portnum, channel_idx, channel_name or None, is_encrypted, is_broadcast,
         to_id, rx_snr, rx_rssi, hop_start, hop_limit, hops_consumed,
         relay_node_hint, packet_id, via_mqtt),
    )
    con.commit()
    con.close()


def prune_live_events(days: int = 7, max_rows: int = 500_000) -> int:
    """Retención propia de mesh_live_events, separada de cleanup_old_data()
    a propósito (esa ya corre con days=30 en producción para otras tablas --
    una tabla nueva y experimental no debe heredar ese número en silencio).
    max_rows es un tope duro de seguridad por si un día de mucho tráfico
    desborda antes de que corra la poda diaria."""
    cutoff = _now() - days * 86400
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("DELETE FROM mesh_live_events WHERE ts < ?", (cutoff,))
    deleted = cur.rowcount

    row = cur.execute("SELECT COUNT(*) FROM mesh_live_events").fetchone()
    total = row[0] if row else 0
    if total > max_rows:
        cur.execute(
            "DELETE FROM mesh_live_events WHERE id <= ("
            " SELECT id FROM mesh_live_events ORDER BY id DESC LIMIT 1 OFFSET ?"
            ")",
            (max_rows,),
        )
        deleted += cur.rowcount

    con.commit()
    con.close()
    return deleted


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 6_371_000
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def record_track_point(
    node_id: str,
    short_name: Optional[str],
    long_name: Optional[str],
    lat: float,
    lon: float,
    altitude: Optional[int],
    speed: Optional[float],
    heading: Optional[int],
    relay_node: Optional[str] = None,
    rx_snr: Optional[float] = None,
    hop_count: Optional[int] = None,
    min_distance_m: float = 100.0,
) -> bool:
    """Insert a track point if the node moved ≥ min_distance_m from its last recorded point."""
    ts = _now()
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute(
        "SELECT lat, lon FROM node_track WHERE node_id = ? ORDER BY ts DESC LIMIT 1",
        (node_id,)
    )
    row = cur.fetchone()
    inserted = False
    if row is None or _haversine_m(row[0], row[1], lat, lon) >= min_distance_m:
        cur.execute(
            "INSERT INTO node_track (node_id, short_name, long_name, lat, lon, altitude, speed, heading, relay_node, rx_snr, hop_count, ts)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (node_id, short_name, long_name, lat, lon, altitude, speed, heading, relay_node, rx_snr, hop_count, ts)
        )
        inserted = True
    con.commit()
    con.close()
    return inserted


def get_node_side_relay(node_id: str) -> Optional[str]:
    """Retorna el relay directamente adyacente al nodo (path[-2] del traceroute más reciente).
    Retorna None si no hay traceroute o si el nodo está conectado directo al BBS."""
    import json
    con = sqlite3.connect(DB_PATH)
    row = con.execute(
        "SELECT path FROM traceroute_paths WHERE target = ? ORDER BY ts DESC LIMIT 1",
        (node_id,)
    ).fetchone()
    con.close()
    if not row:
        return None
    path = json.loads(row[0])
    # path = [BBS, relay1, ..., relayN, node_id]
    # Si len < 3 el nodo está directo al BBS, no hay relay intermedio
    if len(path) < 3:
        return None
    return path[-2]


def resolve_relay_node(relay_short_num: int) -> Optional[str]:
    """Resuelve el último byte del ID de un relay al node_id completo conocido."""
    if not relay_short_num:
        return None
    con = sqlite3.connect(DB_PATH)
    rows = con.execute("SELECT node_id FROM node_stats").fetchall()
    con.close()
    matches = []
    for (nid,) in rows:
        try:
            if int(nid.lstrip("!"), 16) & 0xFF == relay_short_num:
                matches.append(nid)
        except Exception:
            pass
    return matches[0] if len(matches) == 1 else None


def backfill_relay_node(node_id: str, relay_node: str, since_ts: int):
    """Actualiza puntos recientes sin relay del nodo con el relay descubierto por traceroute."""
    con = sqlite3.connect(DB_PATH)
    con.execute(
        "UPDATE node_track SET relay_node = ? WHERE node_id = ? AND relay_node IS NULL AND ts >= ?",
        (relay_node, node_id, since_ts)
    )
    con.commit()
    con.close()


def record_public_message(node_id: str, short_name: Optional[str], long_name: Optional[str], text: str,
                           packet_id: Optional[int] = None) -> None:
    """Guarda un mensaje de texto del canal público (MediumFast, channel_idx 0).
    Tráfico sin cifrar, visible para cualquier nodo en rango -- no es un dato
    nuevo en el sentido de privacidad, pero es la primera vez que el BBS
    retiene el contenido (antes solo se contaba, ver channel_activity).

    packet_id: el id real del paquete Meshtastic, para poder colgarle
    reacciones (tapbacks) despues via record_public_reaction. None si no
    se conoce (p.ej. un mensaje propio partido en varios chunks)."""
    ts = _now()
    con = sqlite3.connect(DB_PATH)
    con.execute(
        "INSERT INTO public_channel_messages (node_id, short_name, long_name, text, ts, packet_id) VALUES (?, ?, ?, ?, ?, ?)",
        (node_id, short_name, long_name, text, ts, packet_id)
    )
    con.commit()
    con.close()


def record_public_reaction(target_packet_id: int, emoji: str, node_id: str,
                            short_name: Optional[str], long_name: Optional[str]) -> None:
    """Guarda una reaccion (tapback) a un mensaje del canal público.
    target_packet_id es el packet_id del mensaje original (decoded.replyId
    de la reaccion) -- si ese mensaje no quedo guardado, la reaccion
    simplemente no se le va a poder adjuntar a nada (ver
    get_recent_public_messages), queda huerfana sin romper nada."""
    ts = _now()
    con = sqlite3.connect(DB_PATH)
    con.execute(
        "INSERT INTO public_channel_reactions (target_packet_id, emoji, node_id, short_name, long_name, ts) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (target_packet_id, emoji, node_id, short_name, long_name, ts)
    )
    con.commit()
    con.close()


def get_recent_public_messages(limit: int = 50) -> list:
    """Devuelve los ultimos `limit` mensajes en orden CRONOLOGICO (mas
    viejo primero, mas nuevo al final) -- pensado para pintarse directo
    como chat sin que el frontend tenga que invertir nada. Cada mensaje
    trae su lista de reacciones ya adjuntada (reactions: [{emoji, node_id,
    short_name, long_name}, ...]), agrupadas por mensaje via packet_id."""
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT id, node_id, short_name, long_name, text, ts, packet_id FROM public_channel_messages "
        "ORDER BY id DESC LIMIT ?",
        (limit,)
    ).fetchall()
    messages = [dict(r) for r in rows]
    messages.reverse()

    packet_ids = sorted({m["packet_id"] for m in messages if m.get("packet_id")})
    reactions_by_target: dict = {}
    if packet_ids:
        placeholders = ",".join("?" for _ in packet_ids)
        rx_rows = con.execute(
            f"SELECT target_packet_id, emoji, node_id, short_name, long_name FROM public_channel_reactions "
            f"WHERE target_packet_id IN ({placeholders}) ORDER BY ts ASC",
            packet_ids
        ).fetchall()
        for r in rx_rows:
            reactions_by_target.setdefault(r["target_packet_id"], []).append({
                "emoji": r["emoji"], "node_id": r["node_id"],
                "short_name": r["short_name"], "long_name": r["long_name"],
            })
    con.close()

    for m in messages:
        m["reactions"] = reactions_by_target.get(m.get("packet_id"), [])
    return messages


def record_traceroute_path(target: str, path: list):
    import json
    ts = _now()
    con = sqlite3.connect(DB_PATH)
    con.execute(
        "INSERT INTO traceroute_paths (target, path, ts) VALUES (?, ?, ?)",
        (target, json.dumps(path), ts)
    )
    con.commit()
    con.close()


def cleanup_old_data(days: int = 7, track_days: int = 30):
    """Elimina registros de series temporales más viejos que `days` días.
    node_track usa `track_days` (por defecto 30).
    node_stats NO se toca (es un registro permanente de nodos)."""
    cutoff = _now() - days * 86400
    track_cutoff = _now() - track_days * 86400
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("DELETE FROM node_stats_minute WHERE minute_ts < ?", (cutoff,))
    cur.execute("DELETE FROM device_metrics WHERE ts < ?", (cutoff,))
    cur.execute("DELETE FROM channel_activity WHERE ts < ?", (cutoff,))
    cur.execute("DELETE FROM public_channel_messages WHERE ts < ?", (cutoff,))
    cur.execute("DELETE FROM node_track WHERE ts < ?", (track_cutoff,))
    cur.execute("DELETE FROM traceroute_paths WHERE ts < ?", (cutoff,))
    deleted = cur.rowcount
    con.commit()
    con.close()
    return deleted


def is_new_node(node_id: str, threshold_days: int = 30) -> bool:
    """Returns True if the node has never been seen or was last seen more than threshold_days ago."""
    cutoff = _now() - threshold_days * 86400
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("SELECT last_seen_ts FROM node_stats WHERE node_id = ?", (node_id,))
    row = cur.fetchone()
    con.close()
    return row is None or row[0] < cutoff


def record_error(sender_id: str):
    ts = _now()
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("""
    INSERT INTO node_stats(node_id, short_name, long_name, first_seen_ts, last_seen_ts, packets_total, errors_total)
    VALUES (?, NULL, NULL, ?, ?, 0, 1)
    ON CONFLICT(node_id) DO UPDATE SET
      last_seen_ts=excluded.last_seen_ts,
      errors_total=node_stats.errors_total+1
    """, (sender_id, ts, ts))
    con.commit()
    con.close()


def update_node_position(node_id: str, lat: float, lon: float, altitude: Optional[int],
                         touch_last_seen: bool = True):
    ts = _now()
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    if touch_last_seen:
        cur.execute("""
        INSERT INTO node_stats (node_id, first_seen_ts, last_seen_ts, lat, lon, altitude, position_ts)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(node_id) DO UPDATE SET
            lat          = excluded.lat,
            lon          = excluded.lon,
            altitude     = excluded.altitude,
            position_ts  = excluded.position_ts,
            last_seen_ts = excluded.last_seen_ts
        """, (node_id, ts, ts, lat, lon, altitude, ts))
    else:
        cur.execute("""
        INSERT INTO node_stats (node_id, first_seen_ts, last_seen_ts, lat, lon, altitude, position_ts)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(node_id) DO UPDATE SET
            lat         = excluded.lat,
            lon         = excluded.lon,
            altitude    = excluded.altitude,
            position_ts = excluded.position_ts
        """, (node_id, ts, ts, lat, lon, altitude, ts))
    con.commit()
    con.close()


def record_environment_metrics(node_id: str, env: dict) -> None:
    ts = _now()
    temp     = env.get("temperature")
    humidity = env.get("relativeHumidity") or env.get("relative_humidity")
    pressure = env.get("barometricPressure") or env.get("barometric_pressure")
    gas      = env.get("gasResistance") or env.get("gas_resistance")
    voltage  = env.get("voltage")
    current  = env.get("current")
    iaq      = env.get("iaq")
    if all(v is None for v in (temp, humidity, pressure, gas, voltage, current, iaq)):
        return
    con = sqlite3.connect(DB_PATH)
    con.execute("""
        INSERT OR REPLACE INTO environment_metrics
        (node_id, ts, temperature, relative_humidity, barometric_pressure,
         gas_resistance, voltage, current, iaq)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (node_id, ts, temp, humidity, pressure, gas, voltage, current, iaq))
    con.commit()
    con.close()


def update_node_status_message(node_id: str, status: str) -> None:
    con = sqlite3.connect(DB_PATH)
    con.execute("UPDATE node_stats SET status_message = ? WHERE node_id = ?", (status, node_id))
    con.commit()
    con.close()


def update_node_partido(node_id: str, lat: float, lon: float) -> Optional[str]:
    partido = get_partido_for_coords(lat, lon)
    if partido:
        con = sqlite3.connect(DB_PATH)
        con.execute("UPDATE node_stats SET partido = ? WHERE node_id = ?", (partido, node_id))
        con.commit()
        con.close()
    return partido


def save_brandsen_weather(data: dict) -> None:
    try:
        with open(_WEATHER_CACHE, "w") as f:
            json.dump(data, f)
    except Exception:
        pass


def load_brandsen_weather() -> Optional[dict]:
    try:
        with open(_WEATHER_CACHE) as f:
            return json.load(f)
    except Exception:
        return None
