// Generador 100% sintético para el modo DEMO de /mesh/live -- nunca llama
// al backend, nunca se persiste, y nunca se mezcla con datos reales (ver el
// plan de /mesh/live). Sirve para poder revisar y aprobar toda la UX del
// mapa en vivo (heatmap, líneas, pulsos, replay) antes de tocar el proceso
// de radio real.
//
// Los nodos "DEM1".."DEM8" están ubicados cerca de la posición real del BBS
// (ver BBS_LAT/BBS_LON en api.py) pero en posiciones inventadas, y cada uno
// trae fijo a qué nivel de evidencia corresponde para poder ejercitar los
// 4 niveles implementados (direct/known_route/neighbor/unknown) de forma
// predecible en la demo.
import type { EvidenceTier, LiveMeshEvent } from "./types";

export const DEMO_BBS_LAT = -38.719946;
export const DEMO_BBS_LON = -62.255695;

export interface DemoNodeConfig {
  node_id: string;
  short_name: string;
  long_name: string;
  lat: number;
  lon: number;
  evidence_tier: EvidenceTier;
  // Interpretado según evidence_tier (ver meshLiveDemoData.ts / MeshLiveMap.tsx):
  // direct -> ignorado (siempre origen->BBS directo)
  // known_route -> cadena de node_id intermedios, origen->...->BBS
  // neighbor -> un solo node_id: el vecino reportado (línea NO llega al BBS)
  // unknown/inferred -> ignorado (sin línea)
  path_node_ids: string[];
  base_snr: number;
  base_rssi: number;
}

export const DEMO_NODES: DemoNodeConfig[] = [
  { node_id: "!demo0001", short_name: "DEM1", long_name: "Nodo Demo 1 (sintético)",
    lat: DEMO_BBS_LAT + 0.021, lon: DEMO_BBS_LON + 0.031,
    evidence_tier: "direct", path_node_ids: [], base_snr: 8.5, base_rssi: -78 },
  { node_id: "!demo0002", short_name: "DEM2", long_name: "Nodo Demo 2 (sintético)",
    lat: DEMO_BBS_LAT - 0.026, lon: DEMO_BBS_LON + 0.016,
    evidence_tier: "direct", path_node_ids: [], base_snr: 6.0, base_rssi: -85 },
  { node_id: "!demo0003", short_name: "DEM3", long_name: "Nodo Demo 3 (sintético)",
    lat: DEMO_BBS_LAT + 0.009, lon: DEMO_BBS_LON - 0.041,
    evidence_tier: "direct", path_node_ids: [], base_snr: 4.5, base_rssi: -92 },
  { node_id: "!demo0004", short_name: "DEM4", long_name: "Nodo Demo 4 (sintético) · Repetidor",
    lat: DEMO_BBS_LAT + 0.082, lon: DEMO_BBS_LON + 0.101,
    evidence_tier: "direct", path_node_ids: [], base_snr: 7.2, base_rssi: -81 },
  { node_id: "!demo0005", short_name: "DEM5", long_name: "Nodo Demo 5 (sintético)",
    lat: DEMO_BBS_LAT - 0.063, lon: DEMO_BBS_LON - 0.092,
    evidence_tier: "neighbor", path_node_ids: ["!demo0003"], base_snr: -2.0, base_rssi: -104 },
  { node_id: "!demo0006", short_name: "DEM6", long_name: "Nodo Demo 6 (sintético)",
    lat: DEMO_BBS_LAT + 0.152, lon: DEMO_BBS_LON + 0.223,
    evidence_tier: "known_route", path_node_ids: ["!demo0004"], base_snr: 1.5, base_rssi: -99 },
  { node_id: "!demo0007", short_name: "DEM7", long_name: "Nodo Demo 7 (sintético)",
    lat: DEMO_BBS_LAT - 0.201, lon: DEMO_BBS_LON + 0.053,
    evidence_tier: "unknown", path_node_ids: [], base_snr: -6.5, base_rssi: -112 },
  { node_id: "!demo0008", short_name: "DEM8", long_name: "Nodo Demo 8 (sintético)",
    lat: DEMO_BBS_LAT + 0.247, lon: DEMO_BBS_LON - 0.298,
    evidence_tier: "unknown", path_node_ids: [], base_snr: -10.0, base_rssi: -118 },
];

const DEMO_PORTNUMS: { portnum: string; weight: number }[] = [
  { portnum: "POSITION_APP", weight: 4 },
  { portnum: "TELEMETRY_APP", weight: 3 },
  { portnum: "NODEINFO_APP", weight: 2 },
  { portnum: "NEIGHBORINFO_APP", weight: 2 },
  { portnum: "TEXT_MESSAGE_APP", weight: 1 },
  { portnum: "TRACEROUTE_APP", weight: 1 },
];
const DEMO_PORTNUM_TOTAL_WEIGHT = DEMO_PORTNUMS.reduce((s, p) => s + p.weight, 0);

function pickPortnum(): string {
  let r = Math.random() * DEMO_PORTNUM_TOTAL_WEIGHT;
  for (const p of DEMO_PORTNUMS) {
    if (r < p.weight) return p.portnum;
    r -= p.weight;
  }
  return "POSITION_APP";
}

function jitter(base: number, spread: number): number {
  return base + (Math.random() - 0.5) * spread;
}

let demoEventIdCounter = 1;

function buildDemoEvent(node: DemoNodeConfig, ts: number): LiveMeshEvent {
  const hopsConsumed = node.evidence_tier === "direct" ? 0 : node.path_node_ids.length + 1;
  return {
    id: demoEventIdCounter++,
    ts,
    node_id: node.node_id,
    short_name: node.short_name,
    long_name: node.long_name,
    lat: node.lat,
    lon: node.lon,
    portnum: pickPortnum(),
    channel_idx: 0,
    channel_name: "MediumFast",
    is_encrypted: false,
    is_broadcast: true,
    rx_snr: Math.round(jitter(node.base_snr, 2) * 10) / 10,
    rx_rssi: Math.round(jitter(node.base_rssi, 6)),
    hop_start: hopsConsumed + 1,
    hop_limit: 1,
    hops_consumed: hopsConsumed,
    via_mqtt: false,
    relay_node_id: node.path_node_ids[0] ?? null,
    // Demo nunca simula traceroute vigente -- queda siempre en null, el
    // modo demo ya muestra "known_route" vía el solo relay_node_id de arriba.
    known_path: null,
    // Demo tampoco simula el nivel "inferred" (grafo de vecinos) ni
    // "speculated" (curated_relay_hints) -- los nodos demo ya tienen su
    // evidence_tier fijo codificado arriba.
    inferred_relay_id: null,
    curated_relay_id: null,
    evidence_tier: node.evidence_tier,
  };
}

/** Arranca la emisión periódica de eventos sintéticos. Devuelve una función
 * para frenarla -- mismo patrón de cleanup que useEffect+setInterval ya usa
 * el resto del proyecto (ver AlertasView.tsx). */
export function startDemoLiveStream(onEvent: (event: LiveMeshEvent) => void, intervalMs = 1500): () => void {
  const id = setInterval(() => {
    const node = DEMO_NODES[Math.floor(Math.random() * DEMO_NODES.length)];
    onEvent(buildDemoEvent(node, Math.floor(Date.now() / 1000)));
  }, intervalMs);
  return () => clearInterval(id);
}

// ── Replay sintético: un par de "días" fijos con eventos ya generados ─────

export interface DemoReplayDay {
  date: string;
  events: LiveMeshEvent[];
}

function dateNDaysAgo(n: number): string {
  const d = new Date();
  d.setDate(d.getDate() - n);
  return d.toISOString().slice(0, 10);
}

function buildDemoReplayDay(date: string, dayOffset: number): DemoReplayDay {
  const dayStart = Math.floor(Date.now() / 1000) - dayOffset * 86400 - (Math.floor(Date.now() / 1000) % 86400);
  const events: LiveMeshEvent[] = [];
  const count = 60 + Math.floor(Math.random() * 60);
  for (let i = 0; i < count; i++) {
    const node = DEMO_NODES[Math.floor(Math.random() * DEMO_NODES.length)];
    const ts = dayStart + Math.floor(Math.random() * 86400);
    events.push(buildDemoEvent(node, ts));
  }
  events.sort((a, b) => a.ts - b.ts);
  return { date, events };
}

let cachedReplayDays: DemoReplayDay[] | null = null;

function getDemoReplayDays(): DemoReplayDay[] {
  if (!cachedReplayDays) {
    cachedReplayDays = [0, 1, 2].map((offset) => buildDemoReplayDay(dateNDaysAgo(offset), offset));
  }
  return cachedReplayDays;
}

export function getDemoReplayDates(): string[] {
  return getDemoReplayDays().map((d) => d.date);
}

export function getDemoReplayEvents(date: string): LiveMeshEvent[] {
  return getDemoReplayDays().find((d) => d.date === date)?.events ?? [];
}
