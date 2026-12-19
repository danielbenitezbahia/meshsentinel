import type { NodesResponse, NeighborsResponse, TreeResponse, GraphResponse, TrackDatesResponse, TrackNodesResponse, TrackPointsResponse, TracePathResponse, TrafficStats, TrafficEvolutionResponse, StatsNodesResponse, NodeDistanceResponse, NodeEventsResponse, ActivityHeatmapResponse, ActivityAlertsResponse, LocalitiesResponse, EnergyDayResponse, VisitRow, GameRow, ContactClickRow, ChannelUtilResponse, RoleStats, SmnPartidoGroup, SmnCortoPlazoResponse, EdesOutage, EdesScraperHealth, FirmsEvent, ActiveAnnouncement, PublicChannelMessage, TropocastLocation, LiveEventsResponse, LiveReplayDatesResponse, LiveReplayDayResponse, LiveReplayEventsResponse, LiveHeatmapResponse } from "./types";

export const API_BASE = "";

export async function fetchGraph(): Promise<GraphResponse> {
  const res = await fetch(`${API_BASE}/api/mesh/graph`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

// altitude=null borra el override (vuelve a relieve/GPS según el toggle)
export async function setNodeAltitudeOverride(
  nodeId: string,
  altitude: number | null,
  secret: string
): Promise<{ ok: boolean; node_id: string; altitude_override: number | null }> {
  const res = await fetch(`${API_BASE}/api/mesh/altitude-override`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ node_id: nodeId, altitude, secret }),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.error || `HTTP ${res.status}`);
  }
  return res.json();
}

export async function fetchNodes(): Promise<NodesResponse> {
  const res = await fetch(`${API_BASE}/api/mesh/nodes`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchNeighbors(nodeId: string): Promise<NeighborsResponse> {
  const res = await fetch(`${API_BASE}/api/mesh/neighbors/${encodeURIComponent(nodeId)}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchTree(nodeId: string): Promise<TreeResponse> {
  const res = await fetch(`${API_BASE}/api/mesh/tree/${encodeURIComponent(nodeId)}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchTrackDates(): Promise<TrackDatesResponse> {
  const res = await fetch(`${API_BASE}/api/tracks/dates`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchTrackNodes(date: string): Promise<TrackNodesResponse> {
  const res = await fetch(`${API_BASE}/api/tracks/${date}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchTrackPoints(date: string, nodeId: string): Promise<TrackPointsResponse> {
  const res = await fetch(`${API_BASE}/api/tracks/${date}/${encodeURIComponent(nodeId)}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchTrackPath(nodeId: string): Promise<TracePathResponse> {
  const res = await fetch(`${API_BASE}/api/tracks/path/${encodeURIComponent(nodeId)}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchTrafficStats(period: string): Promise<TrafficStats> {
  const res = await fetch(`${API_BASE}/api/stats/traffic?period=${period}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchTrafficEvolution(period: string): Promise<TrafficEvolutionResponse> {
  const res = await fetch(`${API_BASE}/api/stats/traffic/evolution?period=${period}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchRoleStats(): Promise<RoleStats> {
  const res = await fetch(`${API_BASE}/api/stats/roles`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchNodeDistance(nodeId: string): Promise<NodeDistanceResponse> {
  const res = await fetch(`${API_BASE}/api/stats/distance/${encodeURIComponent(nodeId)}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchStatsNodes(period: string): Promise<StatsNodesResponse> {
  const res = await fetch(`${API_BASE}/api/stats/nodes?period=${period}&limit=10`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchNodeEvents(period: string): Promise<NodeEventsResponse> {
  const res = await fetch(`${API_BASE}/api/events/nodes?period=${period}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchActivityHeatmap(date: string): Promise<ActivityHeatmapResponse> {
  const res = await fetch(`${API_BASE}/api/activity/heatmap?date=${date}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchActivityAlerts(): Promise<ActivityAlertsResponse> {
  const res = await fetch(`${API_BASE}/api/activity/alerts`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchLocalities(): Promise<LocalitiesResponse> {
  const res = await fetch(`${API_BASE}/api/activity/localities`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchEnergyDay(date: string): Promise<EnergyDayResponse> {
  const res = await fetch(`${API_BASE}/api/energy/day?date=${date}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchVisits(period: "daily" | "monthly" | "yearly"): Promise<{ rows: VisitRow[] }> {
  const res = await fetch(`${API_BASE}/api/admin/visits?period=${period}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function logGame(): Promise<void> {
  await fetch(`${API_BASE}/api/admin/game`, { method: "POST" }).catch(() => {});
}

export async function logContactClick(kind: "info" | "linkedin"): Promise<void> {
  await fetch(`${API_BASE}/api/admin/contact-click?kind=${kind}`, { method: "POST" }).catch(() => {});
}

export async function fetchContactClicks(period: "daily" | "monthly" | "yearly"): Promise<{ rows: ContactClickRow[] }> {
  const res = await fetch(`${API_BASE}/api/admin/contact-clicks?period=${period}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchGames(period: "daily" | "monthly" | "yearly"): Promise<{ rows: GameRow[] }> {
  const res = await fetch(`${API_BASE}/api/admin/games?period=${period}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchChannelUtil(period: string, date?: string): Promise<ChannelUtilResponse> {
  const qs = date ? `period=${period}&date=${date}` : `period=${period}`;
  const res = await fetch(`${API_BASE}/api/stats/channel-util?${qs}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchSmnAlerts(): Promise<{ partidos: SmnPartidoGroup[] }> {
  const res = await fetch(`${API_BASE}/api/alerts/smn`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchSmnCortoPlazo(): Promise<SmnCortoPlazoResponse> {
  const res = await fetch(`${API_BASE}/api/alerts/smn-corto-plazo`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchEdesOutages(): Promise<{ outages: EdesOutage[]; scraped_at: number | null; health: EdesScraperHealth | null }> {
  const res = await fetch(`${API_BASE}/api/alerts/edes`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchFirmsEvents(): Promise<{ events: FirmsEvent[] }> {
  const res = await fetch(`${API_BASE}/api/alerts/firms`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchAnnouncement(): Promise<{ active: ActiveAnnouncement | null }> {
  const res = await fetch(`${API_BASE}/api/alerts/announcement`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchPublicChannel(): Promise<{ messages: PublicChannelMessage[] }> {
  const res = await fetch(`${API_BASE}/api/alerts/public-channel`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchTropocastForecast(): Promise<{ locations: TropocastLocation[] }> {
  const res = await fetch(`${API_BASE}/api/alerts/tropocast`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

// ─── Mapa en vivo (/mesh/live, experimental) ───────────────────────────────

export async function fetchLiveEvents(sinceId = 0, limit = 200): Promise<LiveEventsResponse> {
  const res = await fetch(`${API_BASE}/api/mesh/live/events?since_id=${sinceId}&limit=${limit}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

// Para arrancar el cursor de "En vivo" en el id más reciente sin traer
// eventos -- ver /api/mesh/live/events/latest_id en api.py.
export async function fetchLiveLatestId(): Promise<{ last_id: number }> {
  const res = await fetch(`${API_BASE}/api/mesh/live/events/latest_id`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchLiveReplayDates(): Promise<LiveReplayDatesResponse> {
  const res = await fetch(`${API_BASE}/api/mesh/live/replay/dates`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchLiveReplayDay(date: string): Promise<LiveReplayDayResponse> {
  const res = await fetch(`${API_BASE}/api/mesh/live/replay/${date}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchLiveReplayEvents(date: string, cursor = 0, limit = 500): Promise<LiveReplayEventsResponse> {
  const res = await fetch(`${API_BASE}/api/mesh/live/replay/${date}/events?cursor=${cursor}&limit=${limit}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

export async function fetchLiveHeatmap(windowMins = 60): Promise<LiveHeatmapResponse> {
  const res = await fetch(`${API_BASE}/api/mesh/live/heatmap?window_mins=${windowMins}`);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

