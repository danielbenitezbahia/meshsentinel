import { useState, useEffect, useMemo, useCallback, useRef } from "react";
import type { LiveMeshEvent, MeshNode } from "../types";
import type { ResolvedLiveEvent, HeatmapMode, KnownLiveNode, Heartbeat } from "./MeshLiveMap";
import MeshLiveMap from "./MeshLiveMap";
import MeshLiveEventLog from "./MeshLiveEventLog";
import NodePanel from "./NodePanel";
import {
  DEMO_NODES, DEMO_BBS_LAT, DEMO_BBS_LON,
  startDemoLiveStream, getDemoReplayDates, getDemoReplayEvents,
} from "../meshLiveDemoData";
import { fetchGraph, fetchLiveEvents, fetchLiveLatestId, fetchLiveReplayDates, fetchLiveReplayEvents } from "../api";
import { isRecentEnoughForMap, isHiddenFromMap } from "../mapVisuals";

// Tope de historia en memoria -- alcanza para stats/heatmap de actividad sin
// crecer sin límite en una sesión larga del navegador.
const MAX_EVENT_HISTORY = 2000;
const LOG_VISIBLE_COUNT = 60;
const ACTIVE_NODE_WINDOW_S = 5 * 60;
const RATE_WINDOW_S = 60;

const REPLAY_BASE_INTERVAL_MS = 450;
const REPLAY_SPEEDS = [1, 2, 5, 10];
const REPLAY_PAGE_SIZE = 500;
const REPLAY_MAX_PAGES = 40; // tope defensivo -- ver prune_live_events() en el backend

const LIVE_POLL_MS = 3000;
const GRAPH_POLL_MS = 60_000; // posiciones de nodos cambian lento, no hace falta sondear tan seguido

// "Heartbeat": cada cuánto se re-muestra (más tenue, sin partícula
// viajando) el último known_path conocido de cada nodo todavía activo --
// pedido explícito para tener una señal de "sigue conectado y así llega"
// sin esperar a que pase un paquete nuevo de ESE nodo puntual. Reusa
// ACTIVE_NODE_WINDOW_S como criterio de "todavía activo" (mismo que ya usa
// el stat "N activos" de la topbar) y known_path ya resuelto de eventos
// recibidos -- no dispara ningún traceroute nuevo ni pega al backend, es
// puramente del lado del cliente con datos que ya se recibieron.
const HEARTBEAT_INTERVAL_MS = 60_000;

// Misma posición real del BBS que usa api.py (BBS_LAT/BBS_LON) -- tanto en
// modo demo como en modo real el punto fijo del mapa es el mismo, lo único
// sintético en modo demo son los NODOS alrededor (ver meshLiveDemoData.ts).
const BBS_LAT = DEMO_BBS_LAT;
const BBS_LON = DEMO_BBS_LON;

type DataSource = "demo" | "real";

// Resuelve un known_path crudo ([BBS, relay1, ..., relayN, node_id], ver
// _batch_live_known_paths en api.py) a puntos [origen, relayN, ..., relay1]
// contra el lookup de nodos activo -- se invierte y se le sacan el origen
// (va aparte, el caller ya lo tiene) y el propio BBS (MeshLiveMap lo agrega
// aparte vía extendToBbs, mismo criterio en todos lados). Si algún relay
// intermedio no tiene posición resuelta, se corta ahí -- nunca se "salta"
// el hueco con una línea recta que no sería evidencia real. Usado tanto
// para la línea de un evento puntual (resolveEventPath) como para el
// heartbeat periódico (ver más abajo).
function resolveKnownPath(
  knownPath: string[],
  lookup: Map<string, { lat: number; lon: number }>
): { lat: number; lon: number }[] {
  const intermediateHops = knownPath.slice(1, -1).reverse();
  const points: { lat: number; lon: number }[] = [];
  for (const hopId of intermediateHops) {
    const resolved = lookup.get(hopId);
    if (!resolved) break;
    points.push(resolved);
  }
  return points;
}

// Resuelve los puntos de la línea de un evento (ver ResolvedLiveEvent en
// MeshLiveMap.tsx) contra el lookup de nodos activo (demo o real).
//
// Cuando el backend manda known_path se usa la cadena completa de relays
// reales en vez de solo el último salto (ver resolveKnownPath arriba).
//
// Sin known_path (sin traceroute vigente, caso más común) se cae al único
// dato que trae el propio paquete: relay_node_id, el último salto nomás.
//
// Sin relay_node_id tampoco (el paquete no trajo nada usable) pero
// evidence_tier es "inferred", se usa inferred_relay_id -- el único vecino
// conocido de ese nodo en el grafo de NEIGHBORINFO (ver
// _batch_live_inferred_relays en api.py). Es una suposición, no evidencia
// del paquete en sí, por eso MeshLiveMap la dibuja con un estilo bien
// distinto (ver tierLineStyle("inferred")).
//
// Último recurso, curated_relay_id (evidence_tier "speculated"):
// conocimiento del terreno a mano del operador (ver curated_relay_hints.py
// en el backend), ni siquiera automático. MeshLiveMap la dibuja todavía
// más tenue y sin extenderse hasta el BBS.
function resolveEventPath(
  event: LiveMeshEvent,
  lookup: Map<string, { lat: number; lon: number }>
): { lat: number; lon: number }[] {
  if (event.lat == null || event.lon == null) return [];
  const origin = { lat: event.lat, lon: event.lon };

  if (event.known_path && event.known_path.length >= 2) {
    return [origin, ...resolveKnownPath(event.known_path, lookup)];
  }

  const points = [origin];
  const relayId = event.relay_node_id ?? event.inferred_relay_id ?? event.curated_relay_id;
  if (relayId) {
    const relay = lookup.get(relayId);
    if (relay) points.push(relay);
  }
  return points;
}

const DEMO_NODE_LOOKUP = new Map(DEMO_NODES.map((n) => [n.node_id, { lat: n.lat, lon: n.lon }]));
const KNOWN_DEMO_NODES: KnownLiveNode[] = DEMO_NODES.map((n) => ({
  node_id: n.node_id, short_name: n.short_name, long_name: n.long_name, lat: n.lat, lon: n.lon,
}));

// Sin toggle en la UI (pedido explícito) -- queda fijo en "real". El modo
// demo sigue andando en el código (meshLiveDemoData.ts) por si hace falta
// reactivarlo más adelante, solo que ya no hay forma de elegirlo a mano.
const dataSource: DataSource = "real";

interface Props {
  onSwitchToClassic?: () => void;
}

export default function MeshLiveView({ onSwitchToClassic }: Props) {
  const [viewMode, setViewMode] = useState<"live" | "replay">("live");
  const [heatmapMode, setHeatmapMode] = useState<HeatmapMode>("activity");
  const [history, setHistory] = useState<LiveMeshEvent[]>([]);

  const [realNodes, setRealNodes] = useState<KnownLiveNode[]>([]);
  // Lista completa (MeshNode, no la achicada KnownLiveNode) del mismo fetch
  // de arriba -- solo para alimentar el NodePanel al hacer click en un
  // nodo, que necesita más campos (role, hops_from_bbs, etc.) que los que
  // usa el mapa en sí.
  const [realNodesFull, setRealNodesFull] = useState<MeshNode[]>([]);
  const [selectedNodeId, setSelectedNodeId] = useState<string>("");
  const [replayDates, setReplayDates] = useState<string[]>([]);
  const [replayDate, setReplayDate] = useState<string>("");
  const [replayPlaying, setReplayPlaying] = useState(false);
  const [replaySpeed, setReplaySpeed] = useState(2);
  const [replayIndex, setReplayIndex] = useState(0);
  const [replayEvents, setReplayEvents] = useState<LiveMeshEvent[]>([]);
  const [replayLoading, setReplayLoading] = useState(false);

  const sinceIdRef = useRef(0);
  // Último known_path visto por nodo + cuándo -- alimenta el heartbeat
  // periódico (ver HEARTBEAT_INTERVAL_MS). Solo se llena con eventos
  // realmente en vivo (ver el efecto de sondeo más abajo: el primer
  // sondeo al entrar a "En vivo" se descarta entero, no alimenta esto).
  const knownPathsRef = useRef<Map<string, { path: string[]; lastTs: number }>>(new Map());
  const [heartbeats, setHeartbeats] = useState<Heartbeat[]>([]);

  const nodeLookup = useMemo(() => {
    if (dataSource === "demo") return DEMO_NODE_LOOKUP;
    return new Map(realNodes.map((n) => [n.node_id, { lat: n.lat, lon: n.lon }]));
  }, [realNodes]);
  // El heartbeat (más abajo) lee esto por ref, no como dependencia del
  // efecto -- nodeLookup cambia de identidad cada vez que se refresca el
  // grafo de nodos (GRAPH_POLL_MS, cada 60s), lo que reiniciaba el efecto
  // del heartbeat y disparaba un tick extra cada vez, encima del propio
  // intervalo de 60s del heartbeat.
  const nodeLookupRef = useRef(nodeLookup);
  nodeLookupRef.current = nodeLookup;

  const knownNodes = dataSource === "demo" ? KNOWN_DEMO_NODES : realNodes;

  const nodesById = useMemo(() => new Map(realNodesFull.map((n) => [n.node_id, n])), [realNodesFull]);
  const selectedNode = nodesById.get(selectedNodeId) ?? null;

  const recordKnownPath = useCallback((event: LiveMeshEvent) => {
    if (event.known_path && event.known_path.length >= 2) {
      knownPathsRef.current.set(event.node_id, { path: event.known_path, lastTs: event.ts });
    }
  }, []);

  const appendEvent = useCallback((event: LiveMeshEvent) => {
    recordKnownPath(event);
    setHistory((prev) => {
      const next = prev.length >= MAX_EVENT_HISTORY ? prev.slice(prev.length - MAX_EVENT_HISTORY + 1) : prev.slice();
      next.push(event);
      return next;
    });
  }, [recordKnownPath]);

  const appendEvents = useCallback((events: LiveMeshEvent[]) => {
    if (events.length === 0) return;
    events.forEach(recordKnownPath);
    setHistory((prev) => {
      const next = prev.concat(events);
      return next.length > MAX_EVENT_HISTORY ? next.slice(next.length - MAX_EVENT_HISTORY) : next;
    });
  }, [recordKnownPath]);

  // Reset de historial al cambiar de fuente de datos o de modo -- nunca se
  // mezclan eventos demo con reales, ni eventos de un día de replay con los
  // del anterior.
  useEffect(() => {
    setHistory([]);
    setReplayIndex(0);
    setReplayPlaying(false);
  }, [viewMode, replayDate]);

  // Posiciones de nodos reales -- se usan tanto para los puntos estáticos
  // del mapa como para resolver dónde dibujar el relay de una línea
  // "ruta conocida"/"vecino". Se refresca lento, la topología no cambia
  // paquete a paquete.
  //
  // Mismo filtro de recencia/ocultos que el mapa clásico (isRecentEnoughForMap,
  // isHiddenFromMap en mapVisuals.ts) -- sin esto, node_stats es un registro
  // permanente que nunca se borra, así que un nodo visto por última vez hace
  // meses (ej. de Buenos Aires, Viedma) quedaba dibujado para siempre acá
  // aunque el mapa clásico ya lo supiera viejo y lo escondiera.
  useEffect(() => {
    if (dataSource !== "real") return;
    let cancelled = false;
    const load = () => {
      fetchGraph()
        .then((r) => {
          if (cancelled) return;
          const visible = r.nodes.filter((n) =>
            n.lat != null && n.lon != null &&
            isRecentEnoughForMap(n.last_seen_mins_ago) &&
            !isHiddenFromMap(n.short_name, n.long_name)
          );
          setRealNodesFull(visible);
          setRealNodes(
            visible.map((n) => ({
              node_id: n.node_id,
              short_name: n.short_name || n.node_id,
              long_name: n.long_name || n.node_id,
              lat: n.lat as number,
              lon: n.lon as number,
            }))
          );
        })
        .catch(() => {});
    };
    load();
    const id = setInterval(load, GRAPH_POLL_MS);
    return () => { cancelled = true; clearInterval(id); };
  }, []);

  // Modo en vivo + demo: emisor sintético.
  useEffect(() => {
    if (viewMode !== "live" || dataSource !== "demo") return;
    const stop = startDemoLiveStream(appendEvent, 1500);
    return stop;
  }, [viewMode, appendEvent]);

  // Modo en vivo + real: sondeo (mismo patrón que AlertasView.tsx:
  // useCallback + setInterval + cleanup, PUBLIC_CHANNEL_POLL_MS -> acá
  // LIVE_POLL_MS). since_id por id (cursor), no por ts -- ver api.py.
  //
  // "En vivo" arranca realmente vacío: antes de prender el sondeo normal,
  // se pide /api/mesh/live/events/latest_id para fijar el cursor en el
  // presente. OJO con /api/mesh/live/events?since_id=0 para esto -- ordena
  // ASC desde el evento más viejo que sobrevive en la tabla (hasta 7 días/
  // 500mil filas), así que SU last_id no es "ahora", es apenas `limit`
  // filas más adelante que lo más viejo guardado -- usarlo como cursor
  // hacía que el sondeo normal (cada LIVE_POLL_MS) se fuera "poniendo al
  // día" de a tandas de eventos viejos, mostrando horas de historial como
  // si fuera tráfico recién llegado (bug real, no solo un detalle teórico:
  // tardaba varios minutos en alcanzar el presente en una mesh activa).
  useEffect(() => {
    if (viewMode !== "live" || dataSource !== "real") return;
    let cancelled = false;

    const poll = () => {
      fetchLiveEvents(sinceIdRef.current, 200)
        .then((r) => {
          if (cancelled) return;
          sinceIdRef.current = r.last_id;
          appendEvents(r.events);
        })
        .catch(() => {});
    };

    let id: ReturnType<typeof setInterval> | undefined;
    fetchLiveLatestId()
      .then((r) => {
        if (cancelled) return;
        sinceIdRef.current = r.last_id;
        poll();
        id = setInterval(poll, LIVE_POLL_MS);
      })
      .catch(() => {
        // Sin esto no sabemos desde dónde arrancar -- mejor no sondear
        // nada a ciegas (podría traer el mismo backlog que esto evita)
        // que arrancar con since_id=0 por default.
      });

    return () => { cancelled = true; if (id) clearInterval(id); };
  }, [viewMode, appendEvents]);

  // Heartbeat: solo en modo "live" real (en replay, "todavía conectado"
  // no tiene sentido contra el reloj de un día pasado). Cada tick arma la
  // lista de nodos con known_path cacheado y actividad reciente, resuelve
  // sus puntos contra nodeLookup (vía ref, ver más arriba), y se la pasa a
  // MeshLiveMap para que dibuje la versión tenue.
  //
  // OJO: a propósito NO dispara un tick inmediato al entrar -- ya no hay
  // backfill (ver el efecto de sondeo más arriba), así que al entrar
  // knownPathsRef está vacío y un tick inmediato no haría nada igual, pero
  // mejor no depender de eso: esperar el primer intervalo entero evita
  // cualquier ráfaga si en el futuro vuelve a haber datos cacheados de
  // entrada por otro motivo.
  useEffect(() => {
    if (viewMode !== "live" || dataSource !== "real") {
      setHeartbeats([]);
      return;
    }
    const tick = () => {
      const lookup = nodeLookupRef.current;
      const now = Math.floor(Date.now() / 1000);
      const next: Heartbeat[] = [];
      for (const [nodeId, entry] of knownPathsRef.current) {
        if (now - entry.lastTs > ACTIVE_NODE_WINDOW_S) continue;
        const origin = lookup.get(nodeId);
        if (!origin) continue; // sin posición actual conocida, no hay de dónde arrancar la línea
        const path = [origin, ...resolveKnownPath(entry.path, lookup)];
        next.push({ nodeId, path });
      }
      setHeartbeats(next);
    };
    const id = setInterval(tick, HEARTBEAT_INTERVAL_MS);
    return () => clearInterval(id);
  }, [viewMode]);

  // Fechas de replay disponibles, según la fuente activa.
  useEffect(() => {
    if (viewMode !== "replay") return;
    if (dataSource === "demo") {
      const dates = getDemoReplayDates();
      setReplayDates(dates);
      setReplayDate((d) => d || dates[0] || "");
      return;
    }
    let cancelled = false;
    fetchLiveReplayDates()
      .then((r) => {
        if (cancelled) return;
        setReplayDates(r.dates);
        setReplayDate((d) => (d && r.dates.includes(d) ? d : r.dates[0] || ""));
      })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [viewMode]);

  // Carga del día de replay elegido -- demo: ya generado en memoria. Real:
  // trae todas las páginas del día (cursor-paginado del lado del server,
  // tope defensivo acá por si un día tiene muchísimo tráfico).
  useEffect(() => {
    if (viewMode !== "replay" || !replayDate) { setReplayEvents([]); return; }
    if (dataSource === "demo") {
      setReplayEvents(getDemoReplayEvents(replayDate));
      return;
    }
    let cancelled = false;
    setReplayLoading(true);
    (async () => {
      const all: LiveMeshEvent[] = [];
      let cursor = 0;
      for (let page = 0; page < REPLAY_MAX_PAGES; page++) {
        const r = await fetchLiveReplayEvents(replayDate, cursor, REPLAY_PAGE_SIZE).catch(() => null);
        if (!r || cancelled) break;
        all.push(...r.events);
        if (r.next_cursor == null) break;
        cursor = r.next_cursor;
      }
      if (!cancelled) {
        setReplayEvents(all);
        setReplayLoading(false);
      }
    })();
    return () => { cancelled = true; };
  }, [viewMode, replayDate]);

  useEffect(() => {
    if (viewMode !== "replay" || !replayPlaying) return;
    // OJO: replayIndex a propósito NO está en las dependencias -- si lo
    // estuviera, cada tick dispararía este efecto de nuevo (porque
    // setReplayIndex lo cambia), que tira abajo el interval y arma uno
    // nuevo en cada evento en vez de dejarlo correr tranquilo. El update
    // funcional de setReplayIndex ya lee el valor más reciente sin
    // necesitar que el efecto se reinicie.
    const id = setInterval(() => {
      setReplayIndex((i) => {
        if (i >= replayEvents.length) {
          setReplayPlaying(false);
          return i;
        }
        appendEvent(replayEvents[i]);
        return i + 1;
      });
    }, REPLAY_BASE_INTERVAL_MS / replaySpeed);
    return () => clearInterval(id);
  }, [viewMode, replayPlaying, replaySpeed, replayEvents, appendEvent]);

  const resolvedEvents: ResolvedLiveEvent[] = useMemo(
    () => history.map((ev) => ({
      ...ev,
      path: resolveEventPath(ev, nodeLookup),
    })),
    [history, nodeLookup]
  );

  const referenceTs = history.length > 0 ? history[history.length - 1].ts : Math.floor(Date.now() / 1000);
  const activeNodeCount = useMemo(() => {
    const ids = new Set(history.filter((e) => referenceTs - e.ts <= ACTIVE_NODE_WINDOW_S).map((e) => e.node_id));
    return ids.size;
  }, [history, referenceTs]);
  const knownNodeCount = useMemo(() => new Set(history.map((e) => e.node_id)).size, [history]);
  const packetsPerMin = useMemo(
    () => history.filter((e) => referenceTs - e.ts <= RATE_WINDOW_S).length,
    [history, referenceTs]
  );

  const logEvents = useMemo(() => history.slice(-LOG_VISIBLE_COUNT).reverse(), [history]);
  const mapEvents = useMemo(() => resolvedEvents.slice(-300), [resolvedEvents]);

  return (
    <div className="mesh-live-view">
      {dataSource === "demo" && (
        <div className="mesh-live-demo-banner">
          🧪 MODO DEMO — todos los nodos y la actividad en esta página son <strong>sintéticos</strong>, no son datos reales.
        </div>
      )}

      <div className="mesh-live-topbar">
        <span className="mesh-live-brand">📡 MESH LIVE <span className="mesh-live-brand-sub">(experimental)</span></span>
        <div className="mesh-live-stats">
          <span>{history.length} pkts</span>
          <span>{knownNodeCount} nodos</span>
          <span>{activeNodeCount} activos</span>
          <span>{packetsPerMin}/min</span>
        </div>
        <div className="mesh-live-controls">
          <div className="mesh-live-mode-toggle">
            <button className={viewMode === "live" ? "active" : ""} onClick={() => setViewMode("live")}>En vivo</button>
            <button className={viewMode === "replay" ? "active" : ""} onClick={() => setViewMode("replay")}>Replay</button>
          </div>
          <select value={heatmapMode} onChange={(e) => setHeatmapMode(e.target.value as HeatmapMode)}>
            <option value="off">Heatmap: apagado</option>
            <option value="density">Heatmap: densidad de nodos</option>
            <option value="activity">Heatmap: actividad</option>
          </select>
          {onSwitchToClassic && (
            <button className="mesh-live-switch-btn" onClick={onSwitchToClassic}>🗺 Mapa clásico</button>
          )}
        </div>
      </div>

      {viewMode === "replay" && (
        <div className="mesh-live-replay-bar">
          <select value={replayDate} onChange={(e) => setReplayDate(e.target.value)}>
            {replayDates.length === 0 && <option value="">Sin días disponibles</option>}
            {replayDates.map((d) => <option key={d} value={d}>{d}</option>)}
          </select>
          <button
            onClick={() => setReplayPlaying((p) => !p)}
            disabled={replayEvents.length === 0 || replayLoading}
          >
            {replayLoading ? "Cargando…" : replayPlaying ? "⏸ Pausar" : "▶ Reproducir"}
          </button>
          <input
            type="range" min={0} max={Math.max(0, replayEvents.length - 1)} value={replayIndex}
            onChange={(e) => {
              const idx = Number(e.target.value);
              setReplayPlaying(false);
              setHistory(replayEvents.slice(0, idx + 1));
              setReplayIndex(idx);
            }}
          />
          <span className="mesh-live-replay-progress">{replayIndex}/{replayEvents.length}</span>
          <select value={replaySpeed} onChange={(e) => setReplaySpeed(Number(e.target.value))}>
            {REPLAY_SPEEDS.map((s) => <option key={s} value={s}>{s}×</option>)}
          </select>
        </div>
      )}

      <div className="mesh-live-body">
        <div className="mesh-live-map-wrap">
          <MeshLiveMap
            events={mapEvents}
            knownNodes={knownNodes}
            heatmapMode={heatmapMode}
            bbsLat={BBS_LAT}
            bbsLon={BBS_LON}
            onSelectNode={setSelectedNodeId}
            heartbeats={heartbeats}
          />
        </div>
        <div className="mesh-live-log-wrap">
          <div className="chart-title">Log de eventos</div>
          <MeshLiveEventLog events={logEvents} />
        </div>
      </div>
      {selectedNode && (
        <NodePanel node={selectedNode} onClose={() => setSelectedNodeId("")} side="left" />
      )}
    </div>
  );
}
