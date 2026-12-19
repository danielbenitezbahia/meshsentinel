export interface MeshNode {
  node_id: string;
  short_name: string | null;
  long_name: string | null;
  // CLIENT, CLIENT_MUTE, ROUTER, etc. (ver /api/stats/roles) -- null hasta
  // el primer barrido de NodeDB que lo resuelve (ver traffic_stats.update_node_role).
  role?: string | null;
  last_seen_ts: number | null;
  last_seen_mins_ago: number | null;
  hops_from_bbs: number | null;
  snr_from_bbs: number | null;
  packets_total: number;
  errors_total: number;
  neighbor_count: number;
  lat: number | null;
  lon: number | null;
  altitude: number | null;
  position_ts: number | null;
  altitude_override: number | null;
  channel_util_avg_24h?: number | null;
  battery_level?: number | null;
  voltage?: number | null;
}

export interface Neighbor {
  node_id: string;
  short_name: string | null;
  long_name: string | null;
  snr: number | null;
  snr_reverse: number | null;
  link_stability: number | null;
  link_age_mins: number | null;
  last_seen_mins_ago: number | null;
}

export interface TreeNode extends MeshNode {
  snr_to_parent?: number | null;
  snr_from_parent?: number | null;
  link_stability?: number | null;
  link_age_mins?: number | null;
  children: TreeNode[];
  _truncated?: boolean;
}

export interface GraphFreshness {
  total_links: number;
  oldest_link_mins: number | null;
  newest_link_mins: number | null;
  warning?: string;
}

export interface MeshEdge {
  reporter: string;
  neighbor: string;
  snr: number | null;
  snr_reverse: number | null;
  times_seen: number;
  age_mins: number | null;
}

export interface GraphResponse {
  nodes: MeshNode[];
  edges: MeshEdge[];
  node_count: number;
  edge_count: number;
  graph_freshness: GraphFreshness;
}

export interface NodesResponse {
  nodes: MeshNode[];
  count: number;
}

export interface NeighborsResponse {
  node: string;
  neighbors: Neighbor[];
  count: number;
}

export interface TreeResponse {
  root: string;
  graph_freshness: GraphFreshness;
  tree: TreeNode;
}

export interface TrackNode {
  node_id: string;
  short_name: string | null;
  long_name: string | null;
  pts: number;
  first_ts: number;
  last_ts: number;
}

export interface TrackPoint {
  lat: number;
  lon: number;
  altitude: number | null;
  speed: number | null;
  heading: number | null;
  ts: number;
  relay_node: string | null;
  rx_snr: number | null;
  hop_count: number | null;
  relay_distance_m: number | null;
  relay_short_name: string | null;
  relay_long_name: string | null;
}

export interface TraceHop {
  node_id: string;
  short_name: string | null;
  long_name: string | null;
}

export interface TracePathResponse {
  path: TraceHop[] | null;
  ts: number | null;
}

export interface TrafficTypeEntry {
  count: number;
  pct: number;
}

export interface PrivateChannelEntry {
  name: string;
  count: number;
}

export interface TrafficStats {
  period: string;
  since_ts: number;
  total: number;
  public: {
    total: number;
    pct_of_total: number;
    by_type: Record<string, TrafficTypeEntry>;
  };
  other_mesh: {
    total: number;
    pct_of_total: number;
    by_type: Record<string, TrafficTypeEntry>;
    by_channel: PrivateChannelEntry[];
  };
  private_encrypted: {
    total: number;
    pct_of_total: number;
  };
}

export interface RoleNodeEntry {
  node_id: string;
  short_name: string | null;
  long_name: string | null;
  role: string | null;
}

export interface RoleStatEntry {
  count: number;
  pct: number;
  nodes: RoleNodeEntry[];
}

export interface RoleStats {
  since_ts: number;
  total_active_nodes: number;
  by_role: Record<string, RoleStatEntry>;
}

export interface EvolutionPoint {
  label: string;
  public: number;
  other_mesh: number;
  private_encrypted: number;
}

export interface TrafficEvolutionResponse {
  points: EvolutionPoint[];
}

export interface StatsNodeEntry {
  node_id: string;
  name: string;
  count: number;
}

export interface NodeDistanceResponse {
  node_id: string;
  estimated_distance_km: number;
  estimated_distance_m: number;
  avg_snr: number;
  snr_samples: number;
  model: {
    reference_nodes: number;
    r2: number;
    a: number;
    b: number;
    note: string;
  };
}

export interface StatsNodesResponse {
  public: StatsNodeEntry[];
  other_mesh: StatsNodeEntry[];
  private_encrypted: StatsNodeEntry[];
}

export interface NodeEvent {
  ts: number;
  date: string;
  time: string;
  mins_ago: number;
  node_id: string;
  name: string;
  short_name: string | null;
  long_name: string | null;
  event_type: string;
  hops: number | null;
  snr: number | null;
  heard_by: string | null;
  heard_by_name: string | null;
}

export interface NodeEventsResponse {
  events: NodeEvent[];
  period: string;
  since_ts: number;
}

export interface NodeEnvMetrics {
  temperature:         number | null;
  relative_humidity:   number | null;
  barometric_pressure: number | null;
  gas_resistance:      number | null;
  voltage:             number | null;
  current:             number | null;
  iaq:                 number | null;
  mins_ago:            number | null;
}

export interface LocalityNode {
  node_id:            string;
  name:               string;
  last_seen_mins_ago: number | null;
  env:                NodeEnvMetrics | null;
}

export interface Locality {
  partido: string;
  nodes:   LocalityNode[];
}

export interface LocalitiesResponse {
  localities: Locality[];
}

export interface ActivityAlert {
  alert_type: "gap" | "battery_critical" | "battery_drop";
  node_id: string;
  name: string;
  gap_start: string;
  gap_end: string;
  gap_start_ts: number;
  gap_end_ts: number;
  duration_h: number;
  severity: number;
  battery_level?: number;
  drop?: number;
}

export interface ActivityAlertsResponse {
  alerts: ActivityAlert[];
  since_ts: number;
  checked_at: number;
}

export interface EnergyReading {
  ts: number;
  b: number;   // battery_level 0-100
  v: number | null;  // voltage
}

export interface NodeEnergyData {
  node_id: string;
  name: string;
  readings: EnergyReading[];
  latest_battery: number;
  max_battery: number;
  drop: number;
}

export interface EnergyDayResponse {
  date: string;
  day_start: number;
  day_end: number;
  nodes: NodeEnergyData[];
}

export interface ActivityHeatmapNode {
  node_id: string;
  name: string;
  slots: boolean[];  // 96 booleans: slot 0 = 00:00-00:15, slot 95 = 23:45-24:00
}

export interface ActivityHeatmapResponse {
  date: string;
  nodes: ActivityHeatmapNode[];
}

export interface TrackDatesResponse {
  dates: string[];
}

export interface TrackNodesResponse {
  nodes: TrackNode[];
}

export interface TrackPointsResponse {
  points: TrackPoint[];
}

export interface VisitRow {
  period: string;
  ip: string;
  visits: number;
  ua: string;
  first_ts: number;
  last_ts: number;
  country?: string;
}

export interface ChannelUtilNodeSeries {
  node_id: string;
  name: string;
  util: (number | null)[];
  air_tx: (number | null)[];
}

export interface ChannelUtilResponse {
  period: string;
  labels: string[];
  nodes: ChannelUtilNodeSeries[];
  date?: string;
}

export interface GameRow {
  period: string;
  ip: string;
  games: number;
  first_ts: number;
  last_ts: number;
  country?: string;
}

export interface ContactClickRow {
  period: string;
  ip: string;
  kind: "info" | "linkedin";
  clicks: number;
  first_ts: number;
  last_ts: number;
  country?: string;
}

// ─── Alertas ────────────────────────────────────────────────────────────

// Mismo formato que usa el resumen diario por LoRa (11 y 18hs): agrupado
// por partido, con color de severidad e ícono por tipo de fenómeno.
export interface SmnGroupedAlert {
  title: string;
  severity: string | null;
  severity_color: string;
  severity_label: string;
  icon: string;
  window_text: string;
  onset: string | null;
  expires: string | null;
}

export interface SmnPartidoGroup {
  partido: string;
  alerts: SmnGroupedAlert[];
}

export interface SmnCortoPlazoItem {
  dc_date: string;
  title: string;
  phenomenon: string;
  description_clean: string;
  affected_partidos: string[];
}

export interface SmnCortoPlazoResponse {
  updated_at: number | null;
  items: SmnCortoPlazoItem[];
}

export interface EdesOutage {
  outage_date: string;
  locality: string;
  time_start: string;
  time_end: string;
  streets: string;
  raw_line: string;
}

export interface EdesScraperHealth {
  last_run_ts: number | null;
  last_run_ok: boolean | null;
  last_day_blocks_found: number | null;
  last_rows_found: number | null;
  last_error: string | null;
  looks_broken: boolean;
}

export interface FirmsEvent {
  event_id: string;
  latest_latitude: number;
  latest_longitude: number;
  partidos: string[];
  satellites: string[];
  pass_count: number;
  max_frp: number;
  current_level: number;
  has_high_confidence: boolean;
  status: string;
  first_seen: string;
  last_seen: string;
}

export interface ActiveAnnouncement {
  text: string;
  expires: string;
}

export interface PublicChannelReaction {
  emoji: string;
  node_id: string;
  short_name: string | null;
  long_name: string | null;
}

export interface PublicChannelMessage {
  id: number;
  node_id: string;
  short_name: string | null;
  long_name: string | null;
  text: string;
  ts: number;
  mins_ago: number | null;
  packet_id: number | null;
  reactions: PublicChannelReaction[];
}

export interface TropocastFrame {
  offset_hour: number;
  valid_at: string;
  local_time: string | null;
  score: number;
  coverage_percent: number;
}

export interface TropocastLocation {
  name: string;
  lat: number;
  lon: number;
  radius_km: number;
  model_run: string;
  fetched_at: number;
  data_status: string;
  frames: TropocastFrame[];
}

// ─── Mapa en vivo (/mesh/live, experimental) ───────────────────────────────

// Nivel de evidencia de un evento: qué tan seguros estamos de la línea/pulso
// que se dibuja a partir de él. Calculado del lado del servidor (api.py),
// el frontend solo renderiza -- ver el plan en docs internas de la sesión.
// "speculated" es el más débil de los que sí dibujan algo: conocimiento del
// terreno a mano del operador (ver curated_relay_hints.py), no evidencia
// automática de ningún tipo.
export type EvidenceTier = "direct" | "known_route" | "neighbor" | "inferred" | "speculated" | "unknown";

export interface LiveMeshEvent {
  id: number;
  ts: number;
  node_id: string;
  short_name: string | null;
  long_name: string | null;
  lat: number | null;
  lon: number | null;
  portnum: string;
  channel_idx: number;
  channel_name: string | null;
  is_encrypted: boolean;
  is_broadcast: boolean;
  rx_snr: number | null;
  rx_rssi: number | null;
  hop_start: number | null;
  hop_limit: number | null;
  hops_consumed: number | null;
  via_mqtt: boolean;
  relay_node_id: string | null;
  // Camino completo [BBS, relay1, ..., node_id] vía traceroute vigente
  // (ver _batch_live_known_paths en api.py), solo cuando evidence_tier es
  // "known_route" por esta vía -- null no implica "sin relay", relay_node_id
  // puede seguir presente igual.
  known_path: string[] | null;
  // Candidato a relay sacado del grafo de vecinos (node_neighbors), NO del
  // propio paquete -- solo presente cuando evidence_tier es "inferred"
  // (un solo salto, sin relay_node_hint resuelto, pero el nodo tiene
  // exactamente un vecino conocido). Ver _batch_live_inferred_relays en api.py.
  inferred_relay_id: string | null;
  // Relay de infraestructura conocido a mano por el operador (ver
  // curated_relay_hints.py en el backend) -- explícitamente especulativo,
  // solo presente cuando evidence_tier es "speculated" (ningún otro tier
  // dio evidencia, ni siquiera el grafo de vecinos).
  curated_relay_id: string | null;
  evidence_tier: EvidenceTier;
}

export interface LiveEventsResponse {
  events: LiveMeshEvent[];
  last_id: number;
  server_ts: number;
}

export interface LiveReplayDatesResponse {
  dates: string[];
}

export interface LiveReplayDayNode {
  node_id: string;
  short_name: string | null;
  long_name: string | null;
  event_count: number;
  first_ts: number;
  last_ts: number;
}

export interface LiveReplayDayResponse {
  date: string;
  nodes: LiveReplayDayNode[];
  event_count_total: number;
}

export interface LiveReplayEventsResponse {
  events: LiveMeshEvent[];
  next_cursor: number | null;
}

export interface LiveHeatmapPoint {
  node_id: string;
  lat: number;
  lon: number;
  weight: number;
}

export interface LiveHeatmapResponse {
  window_mins: number;
  points: LiveHeatmapPoint[];
  max_weight: number;
  generated_at: number;
}

