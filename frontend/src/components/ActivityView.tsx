import { useState, useEffect, useCallback, useRef } from "react";
import { fetchActivityHeatmap, fetchActivityAlerts, fetchLocalities, fetchEnergyDay, fetchVisits, fetchGames, fetchContactClicks } from "../api";
import { todayAR, addDays, formatDateLabel } from "../dateUtils";
import type { ActivityHeatmapNode, ActivityAlert, Locality, NodeEnvMetrics, NodeEnergyData, EnergyReading, VisitRow, GameRow, ContactClickRow } from "../types";

const HOURS = Array.from({ length: 24 }, (_, i) => i);
const REFRESH_MS      = 15 * 60 * 1000;  // 15 min — refresca todo
const ALERTS_EXTRA_MS =  5 * 60 * 1000;  // alerts también cada 5 min

function slotLabel(slot: number): string {
  const h = String(Math.floor(slot / 2)).padStart(2, "0");
  const m = slot % 2 === 0 ? "00" : "30";
  return `${h}:${m}`;
}

function formatDuration(h: number): string {
  const totalMin = Math.round(h * 60);
  const hh = Math.floor(totalMin / 60);
  const mm = totalMin % 60;
  return mm === 0 ? `${hh}h` : `${hh}h ${mm}m`;
}

// ── Battery sparkline ─────────────────────────────────────────────────────────
function BatterySparkline({ energy, dayStart, dayEnd }: {
  energy: NodeEnergyData;
  dayStart: number;
  dayEnd: number;
}) {
  const W = 58, H = 16;
  const { readings, latest_battery, drop } = energy;
  if (!readings.length) return null;

  const span = dayEnd - dayStart || 1;
  const pts = readings.map((r: EnergyReading) => {
    const x = ((r.ts - dayStart) / span) * W;
    const y = H - (r.b / 100) * H;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(" ");

  const color = latest_battery < 20 ? "#ef4444"
              : drop >= 20          ? "#f97316"
              : latest_battery < 40 ? "#facc15"
              :                       "#4ade80";

  return (
    <div className="hm-battery-wrap">
      <svg width={W} height={H} className="hm-sparkline">
        <polyline points={pts} fill="none" stroke={color} strokeWidth="1.5" strokeLinejoin="round" />
      </svg>
      <span className="hm-battery-pct" style={{ color }}>{latest_battery}%</span>
    </div>
  );
}

// ── Heatmap row ──────────────────────────────────────────────────────────────
function NodeRow({ node, today, energy, dayStart, dayEnd, onSlotHover, onSlotLeave, onNameClick }: {
  node: ActivityHeatmapNode;
  today: boolean;
  energy?: NodeEnergyData;
  dayStart: number;
  dayEnd: number;
  onSlotHover: (text: string, e: React.MouseEvent) => void;
  onSlotLeave: () => void;
  onNameClick: (text: string, e: React.MouseEvent) => void;
}) {
  const hasAnyActivity = node.slots.some(Boolean);
  return (
    <div className={`heatmap-row ${!hasAnyActivity ? "heatmap-row-silent" : ""}`}>
      <div
        className="heatmap-name"
        title={`${node.name} (${node.node_id})`}
        onClick={e => onNameClick(`${node.name}  ·  ${node.node_id}`, e)}
        style={{ cursor: "pointer" }}
      >
        <span className="hm-node-label">{node.name}</span>
        {energy && energy.readings.length > 0 && (
          <BatterySparkline energy={energy} dayStart={dayStart} dayEnd={dayEnd} />
        )}
      </div>
      <div className="heatmap-slots">
        {HOURS.map(h => (
          <div key={h} className="heatmap-hour-group">
            {[0, 1].map(q => {
              const slotIdx  = h * 2 + q;
              const active   = node.slots[slotIdx];
              const nowSlot  = (new Date().getUTCHours() - 3 + 24) % 24 * 2 + (new Date().getUTCMinutes() >= 30 ? 1 : 0);
              const isFuture = today && slotIdx >= nowSlot;
              const tipText  = `${node.name}  ${slotLabel(slotIdx)} – ${slotLabel(Math.min(slotIdx + 1, 47))}`;
              return (
                <div
                  key={q}
                  className={`heatmap-slot ${active ? "hm-active" : isFuture ? "hm-future" : "hm-inactive"}`}
                  onMouseEnter={e => onSlotHover(tipText, e)}
                  onMouseMove={e => onSlotHover(tipText, e)}
                  onMouseLeave={onSlotLeave}
                />
              );
            })}
          </div>
        ))}
      </div>
    </div>
  );
}

// ── Alert card ───────────────────────────────────────────────────────────────
function AlertCard({ alert }: { alert: ActivityAlert }) {
  const isBatteryCritical = alert.alert_type === "battery_critical";
  const isBatteryDrop     = alert.alert_type === "battery_drop";
  const isBattery         = isBatteryCritical || isBatteryDrop;

  const label = isBatteryCritical ? "Batería crítica"
              : isBatteryDrop     ? `Caída de batería  −${alert.drop}%`
              :                     "Posible caída de batería";

  const cardClass = `alert-card ${isBatteryCritical ? "alert-card-critical" : isBatteryDrop ? "alert-card-battery" : ""}`;

  return (
    <div className={cardClass}>
      <div className="alert-card-top">
        <span className="alert-node-name" title={alert.node_id}>{alert.name}</span>
        {isBattery && alert.battery_level != null
          ? <span className="alert-battery-pct" style={{ color: isBatteryCritical ? "#ef4444" : "#f97316" }}>{alert.battery_level}%</span>
          : <span className="alert-duration">{formatDuration(alert.duration_h)}</span>
        }
      </div>
      <div className="alert-time-range">
        {alert.gap_start} <span className="alert-arrow">→</span> {alert.gap_end}
      </div>
      <div className="alert-label">{label}</div>
    </div>
  );
}

// ── Env metric row ───────────────────────────────────────────────────────────
function EnvRow({ label, value, unit }: { label: string; value: number | null; unit: string }) {
  if (value == null) return null;
  return (
    <div className="loc-env-row">
      <span className="loc-env-label">{label}</span>
      <span className="loc-env-value">{typeof value === "number" ? value.toFixed(1) : value}{unit}</span>
    </div>
  );
}

function LocalityNodeCard({ node }: { node: import("../types").LocalityNode }) {
  const env: NodeEnvMetrics | null = node.env;
  const hasEnv = env && Object.values(env).some((v, i) => i < 7 && v != null);
  return (
    <div className="loc-node-card">
      <div className="loc-node-header">
        <span className="loc-node-name">{node.name}</span>
        {node.last_seen_mins_ago != null && (
          <span className="loc-node-ago">{node.last_seen_mins_ago}m</span>
        )}
      </div>
      {hasEnv && env && (
        <div className="loc-env-grid">
          <EnvRow label="Temp"   value={env.temperature}         unit="°C" />
          <EnvRow label="Hum"    value={env.relative_humidity}   unit="%" />
          <EnvRow label="Pres"   value={env.barometric_pressure} unit=" hPa" />
          <EnvRow label="Volt"   value={env.voltage}             unit=" V" />
          <EnvRow label="IAQ"    value={env.iaq}                 unit="" />
        </div>
      )}
    </div>
  );
}

// ── Localities panel ─────────────────────────────────────────────────────────
function LocalitiesPanel({ localities, loading, onTitleClick }: { localities: Locality[]; loading: boolean; onTitleClick: () => void }) {
  return (
    <div className="localities-panel">
      <div className="alerts-panel-header">
        <span className="alerts-panel-title" onClick={onTitleClick} style={{ cursor: "default", userSelect: "none" }}>Localidades</span>
        {loading && <span className="alerts-spinner">↻</span>}
      </div>

      {!loading && localities.length === 0 && (
        <div className="alerts-empty">
          <div className="alerts-empty-icon">📍</div>
          <div>Sin nodos con coordenadas asignadas</div>
          <div className="alerts-empty-sub">Los nodos se asignan a un partido cuando envían posición GPS</div>
        </div>
      )}

      <div className="localities-list">
        {localities.map(loc => (
          <div key={loc.partido} className="locality-group">
            <div className="locality-name">
              {loc.partido}
              <span className="locality-count">{loc.nodes.length}</span>
            </div>
            {loc.nodes.map(n => (
              <LocalityNodeCard key={n.node_id} node={n} />
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}

// ── Visits modal ─────────────────────────────────────────────────────────────
function parseUA(ua: string): string {
  if (!ua) return "—";
  const mob = /Android|iPhone|iPad|iPod/i.test(ua);
  const browser =
    /Edg\//i.test(ua)     ? "Edge" :
    /OPR\//i.test(ua)     ? "Opera" :
    /Chrome\//i.test(ua)  ? "Chrome" :
    /Firefox\//i.test(ua) ? "Firefox" :
    /Safari\//i.test(ua)  ? "Safari" : "otro";
  const os =
    /iPhone/i.test(ua)   ? "iPhone" :
    /iPad/i.test(ua)     ? "iPad" :
    /Android/i.test(ua)  ? "Android" :
    /Windows/i.test(ua)  ? "Windows" :
    /Mac OS/i.test(ua)   ? "macOS" :
    /Linux/i.test(ua)    ? "Linux" : "otro";
  return `${browser} · ${os}${mob ? " 📱" : ""}`;
}

function fmtTs(ts: number): string {
  return new Date(ts * 1000).toLocaleTimeString("es-AR", { hour: "2-digit", minute: "2-digit" });
}

function countryFlag(code?: string): string {
  if (!code || code.length !== 2) return "—";
  if (code === "LO") return "🏠";
  const a = code.charCodeAt(0) - 65;
  const b = code.charCodeAt(1) - 65;
  if (a < 0 || a > 25 || b < 0 || b > 25) return code;
  return (
    String.fromCodePoint(0x1F1E6 + a) +
    String.fromCodePoint(0x1F1E6 + b)
  );
}

const CONTACT_KIND_LABEL: Record<ContactClickRow["kind"], string> = {
  info: "ℹ️ Info",
  linkedin: "💼 LinkedIn",
};

function VisitsModal({ onClose, initialSection = "visits" }: { onClose: () => void; initialSection?: "visits" | "contacto" }) {
  const [section, setSection] = useState<"visits" | "games" | "contacto">(initialSection);
  const [period, setPeriod] = useState<"daily" | "monthly" | "yearly">("daily");
  const [rows, setRows]       = useState<VisitRow[]>([]);
  const [gameRows, setGameRows] = useState<GameRow[]>([]);
  const [contactRows, setContactRows] = useState<ContactClickRow[]>([]);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    setLoading(true);
    if (section === "visits") {
      fetchVisits(period)
        .then(d => setRows(d.rows))
        .catch(() => setRows([]))
        .finally(() => setLoading(false));
    } else if (section === "games") {
      fetchGames(period)
        .then(d => setGameRows(d.rows))
        .catch(() => setGameRows([]))
        .finally(() => setLoading(false));
    } else {
      fetchContactClicks(period)
        .then(d => setContactRows(d.rows))
        .catch(() => setContactRows([]))
        .finally(() => setLoading(false));
    }
  }, [period, section]);

  // Group visit rows by period label
  const grouped = rows.reduce<Record<string, VisitRow[]>>((acc, r) => {
    (acc[r.period] ??= []).push(r);
    return acc;
  }, {});
  const totalByPeriod = Object.fromEntries(
    Object.entries(grouped).map(([p, rs]) => [p, rs.reduce((s, r) => s + r.visits, 0)])
  );

  // Group game rows by period label
  const gameGrouped = gameRows.reduce<Record<string, GameRow[]>>((acc, r) => {
    (acc[r.period] ??= []).push(r);
    return acc;
  }, {});
  const gameTotalByPeriod = Object.fromEntries(
    Object.entries(gameGrouped).map(([p, rs]) => [p, rs.reduce((s, r) => s + r.games, 0)])
  );

  // Group contact-click rows by period label
  const contactGrouped = contactRows.reduce<Record<string, ContactClickRow[]>>((acc, r) => {
    (acc[r.period] ??= []).push(r);
    return acc;
  }, {});
  const contactTotalByPeriod = Object.fromEntries(
    Object.entries(contactGrouped).map(([p, rs]) => [p, rs.reduce((s, r) => s + r.clicks, 0)])
  );

  return (
    <div className="visits-backdrop" onClick={onClose}>
      <div className="visits-modal" onClick={e => e.stopPropagation()}>
        <div className="visits-header">
          <div className="visits-section-tabs">
            <button
              className={`visits-section-tab${section === "visits" ? " visits-section-tab-active" : ""}`}
              onClick={() => setSection("visits")}
            >Visitas</button>
            <button
              className={`visits-section-tab${section === "games" ? " visits-section-tab-active" : ""}`}
              onClick={() => setSection("games")}
            >Partidas</button>
            <button
              className={`visits-section-tab${section === "contacto" ? " visits-section-tab-active" : ""}`}
              onClick={() => setSection("contacto")}
            >Contacto</button>
          </div>
          <div className="visits-tabs">
            {(["daily", "monthly", "yearly"] as const).map(p => (
              <button
                key={p}
                className={`visits-tab${period === p ? " visits-tab-active" : ""}`}
                onClick={() => setPeriod(p)}
              >
                {p === "daily" ? "Diario" : p === "monthly" ? "Mensual" : "Anual"}
              </button>
            ))}
          </div>
          <button className="visits-close" onClick={onClose}>✕</button>
        </div>

        <div className="visits-body">
          {loading && <div className="visits-loading">Cargando...</div>}

          {/* Visits section */}
          {!loading && section === "visits" && rows.length === 0 && <div className="visits-empty">Sin registros aún</div>}
          {!loading && section === "visits" && Object.entries(grouped).map(([p, pRows]) => (
            <div key={p} className="visits-group">
              <div className="visits-group-header">
                <span className="visits-period">{p}</span>
                <span className="visits-period-total">{totalByPeriod[p]} visita{totalByPeriod[p] !== 1 ? "s" : ""}</span>
              </div>
              <table className="visits-table">
                <tbody>
                  {pRows.map((r, i) => (
                    <tr key={i} className="visits-row">
                      <td className="visits-country">{countryFlag(r.country)}</td>
                      <td className="visits-ip">{r.ip}</td>
                      <td className="visits-count">{r.visits}×</td>
                      <td className="visits-ua">{parseUA(r.ua)}</td>
                      {period === "daily" && (
                        <td className="visits-time">{fmtTs(r.first_ts)}{r.first_ts !== r.last_ts ? ` – ${fmtTs(r.last_ts)}` : ""}</td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}

          {/* Games section */}
          {!loading && section === "games" && gameRows.length === 0 && <div className="visits-empty">Sin partidas aún</div>}
          {!loading && section === "games" && Object.entries(gameGrouped).map(([p, pRows]) => (
            <div key={p} className="visits-group">
              <div className="visits-group-header">
                <span className="visits-period">{p}</span>
                <span className="visits-period-total">{gameTotalByPeriod[p]} partida{gameTotalByPeriod[p] !== 1 ? "s" : ""}</span>
              </div>
              <table className="visits-table">
                <tbody>
                  {pRows.map((r, i) => (
                    <tr key={i} className={`visits-row${r.games > 1 ? " visits-row-repeat" : ""}`}>
                      <td className="visits-country">{countryFlag(r.country)}</td>
                      <td className="visits-ip">{r.ip}</td>
                      <td className="visits-count">{r.games}×</td>
                      {r.games > 1 && <td className="visits-repeat-badge">volvió a jugar</td>}
                      {r.games === 1 && <td></td>}
                      {period === "daily" && (
                        <td className="visits-time">{fmtTs(r.first_ts)}{r.first_ts !== r.last_ts ? ` – ${fmtTs(r.last_ts)}` : ""}</td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}

          {/* Contact clicks section */}
          {!loading && section === "contacto" && contactRows.length === 0 && <div className="visits-empty">Sin clicks aún</div>}
          {!loading && section === "contacto" && Object.entries(contactGrouped).map(([p, pRows]) => (
            <div key={p} className="visits-group">
              <div className="visits-group-header">
                <span className="visits-period">{p}</span>
                <span className="visits-period-total">{contactTotalByPeriod[p]} click{contactTotalByPeriod[p] !== 1 ? "s" : ""}</span>
              </div>
              <table className="visits-table">
                <tbody>
                  {pRows.map((r, i) => (
                    <tr key={i} className="visits-row">
                      <td className="visits-country">{countryFlag(r.country)}</td>
                      <td className="visits-ip">{r.ip}</td>
                      <td className="visits-count">{r.clicks}×</td>
                      <td className="visits-ua">{CONTACT_KIND_LABEL[r.kind]}</td>
                      {period === "daily" && (
                        <td className="visits-time">{fmtTs(r.first_ts)}{r.first_ts !== r.last_ts ? ` – ${fmtTs(r.last_ts)}` : ""}</td>
                      )}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

// ── Main view ────────────────────────────────────────────────────────────────
export default function ActivityView() {
  const [date, setDate]           = useState<string>(todayAR);
  const [nodes, setNodes]         = useState<ActivityHeatmapNode[]>([]);
  const [loadingHeat, setLoadingHeat]   = useState(false);
  const [errorHeat, setErrorHeat]       = useState<string | null>(null);

  const [alerts, setAlerts]             = useState<ActivityAlert[]>([]);
  const [loadingAlerts, setLoadingAlerts] = useState(false);
  const [alertsCheckedAt, setAlertsCheckedAt] = useState<number | null>(null);

  const [localities, setLocalities]     = useState<Locality[]>([]);
  const [loadingLoc, setLoadingLoc]     = useState(false);

  const [energyMap, setEnergyMap]       = useState<Map<string, NodeEnergyData>>(new Map());
  const [dayBounds, setDayBounds]       = useState<{ start: number; end: number } | null>(null);
  const [nodeSearch, setNodeSearch]     = useState("");
  const [tooltip, setTooltip]           = useState<{ text: string; x: number; y: number } | null>(null);
  const nameTipTimerRef  = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [showVisits, setShowVisits]     = useState(false);
  const [visitsInitialSection, setVisitsInitialSection] = useState<"visits" | "contacto">("visits");
  const analysisClicksRef = useRef<number[]>([]);
  const localidadesClicksRef = useRef<number[]>([]);

  const handleSlotHover = useCallback((text: string, e: React.MouseEvent) => {
    setTooltip({ text, x: e.clientX, y: e.clientY });
  }, []);
  const handleSlotLeave = useCallback(() => setTooltip(null), []);
  const handleNameClick = useCallback((text: string, e: React.MouseEvent) => {
    if (nameTipTimerRef.current) clearTimeout(nameTipTimerRef.current);
    setTooltip({ text, x: e.clientX, y: e.clientY - 40 });
    nameTipTimerRef.current = setTimeout(() => setTooltip(null), 2500);
  }, []);

  const today = todayAR();
  const heatTimerRef   = useRef<ReturnType<typeof setInterval> | null>(null);
  const alertsTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const loadHeatmap = useCallback(async (d: string) => {
    setLoadingHeat(true);
    setErrorHeat(null);
    try {
      const data = await fetchActivityHeatmap(d);
      setNodes(data.nodes);
    } catch (e) {
      setErrorHeat(`Error: ${e}`);
    } finally {
      setLoadingHeat(false);
    }
  }, []);

  const loadAlerts = useCallback(async () => {
    setLoadingAlerts(true);
    try {
      const data = await fetchActivityAlerts();
      setAlerts(data.alerts);
      setAlertsCheckedAt(data.checked_at);
    } catch { /* silently keep last data */ }
    finally { setLoadingAlerts(false); }
  }, []);

  const loadLocalities = useCallback(async () => {
    setLoadingLoc(true);
    try {
      const data = await fetchLocalities();
      setLocalities(data.localities);
    } catch { /* silently keep last data */ }
    finally { setLoadingLoc(false); }
  }, []);

  const loadEnergy = useCallback(async (d: string) => {
    try {
      const data = await fetchEnergyDay(d);
      const map = new Map<string, NodeEnergyData>();
      data.nodes.forEach(n => map.set(n.node_id, n));
      setEnergyMap(map);
      setDayBounds({ start: data.day_start, end: data.day_end });
    } catch { /* silently keep last data */ }
  }, []);

  // Carga inicial y refresh de 15 min para todo
  useEffect(() => {
    const refresh = () => {
      const d = todayAR();
      loadHeatmap(d);
      loadAlerts();
      loadLocalities();
      loadEnergy(d);
    };
    refresh();
    heatTimerRef.current = setInterval(refresh, REFRESH_MS);
    return () => { if (heatTimerRef.current) clearInterval(heatTimerRef.current); };
  }, [loadHeatmap, loadAlerts, loadLocalities, loadEnergy]);

  // Alerts también cada 5 min
  useEffect(() => {
    alertsTimerRef.current = setInterval(loadAlerts, ALERTS_EXTRA_MS);
    return () => { if (alertsTimerRef.current) clearInterval(alertsTimerRef.current); };
  }, [loadAlerts]);

  const handleAnalysisClick = useCallback(() => {
    const now = Date.now();
    const recent = [...analysisClicksRef.current, now].filter(t => now - t < 3000);
    analysisClicksRef.current = recent;
    if (recent.length >= 5) {
      analysisClicksRef.current = [];
      setVisitsInitialSection("visits");
      setShowVisits(true);
    }
  }, []);

  const handleLocalidadesClick = useCallback(() => {
    const now = Date.now();
    const recent = [...localidadesClicksRef.current, now].filter(t => now - t < 3000);
    localidadesClicksRef.current = recent;
    if (recent.length >= 5) {
      localidadesClicksRef.current = [];
      setVisitsInitialSection("contacto");
      setShowVisits(true);
    }
  }, []);

  // Recarga heatmap y energía cuando cambia la fecha (manual)
  useEffect(() => {
    loadHeatmap(date);
    loadEnergy(date);
  }, [date, loadHeatmap, loadEnergy]);

  const goDay = (delta: number) => {
    const next = addDays(date, delta);
    if (next <= today) setDate(next);
  };

  const filteredNodes = nodeSearch.trim()
    ? nodes.filter(n => n.name.toLowerCase().includes(nodeSearch.toLowerCase()))
    : nodes;
  const activeCount = nodes.filter(n => n.slots.some(Boolean)).length;
  const checkedLabel = alertsCheckedAt
    ? new Date(alertsCheckedAt * 1000).toLocaleTimeString("es-AR", { hour: "2-digit", minute: "2-digit" })
    : null;

  return (
    <>
    <div className="heatmap-view">
      {tooltip && (
        <div className="hm-tooltip" style={{ left: tooltip.x + 12, top: tooltip.y - 36 }}>
          {tooltip.text}
        </div>
      )}
      {/* Toolbar */}
      <div className="heatmap-toolbar">
        <span className="stats-title">Actividad</span>
        <div className="heatmap-nav">
          <button className="hm-nav-btn" onClick={() => goDay(-1)}>←</button>
          <input
            type="date"
            className="hm-date-input"
            value={date}
            max={today}
            onChange={e => { if (e.target.value) setDate(e.target.value); }}
          />
          <button className="hm-nav-btn" onClick={() => goDay(1)} disabled={date >= today}>→</button>
        </div>
        <span className="heatmap-summary">
          {formatDateLabel(date)}
          {!loadingHeat && ` · ${activeCount} nodo${activeCount !== 1 ? "s" : ""} activo${activeCount !== 1 ? "s" : ""}`}
        </span>
      </div>

      {/* 3 columnas */}
      <div className="heatmap-main">

        {/* Col 1: Heatmap (50%) */}
        <div className="heatmap-table-wrap">
          {loadingHeat && <div className="stats-loading">Cargando...</div>}
          {errorHeat   && <div className="stats-error">{errorHeat}</div>}
          {!loadingHeat && !errorHeat && (
            <>
              <div className="heatmap-header-row">
                <div className="heatmap-name heatmap-name-header">
                  <span className="hm-header-label">Nodo</span>
                  <input
                    className="hm-search"
                    placeholder="filtrar..."
                    value={nodeSearch}
                    onChange={e => setNodeSearch(e.target.value)}
                  />
                </div>
                <div className="heatmap-slots heatmap-hour-headers">
                  {HOURS.map(h => (
                    <div key={h} className="heatmap-hour-group heatmap-hour-label">
                      {String(h).padStart(2, "0")}
                    </div>
                  ))}
                </div>
              </div>
              <div className="heatmap-body">
                {filteredNodes.map(node => (
                  <NodeRow
                    key={node.node_id}
                    node={node}
                    today={date === today}
                    energy={energyMap.get(node.node_id)}
                    dayStart={dayBounds?.start ?? 0}
                    dayEnd={dayBounds?.end ?? 86400}
                    onSlotHover={handleSlotHover}
                    onSlotLeave={handleSlotLeave}
                    onNameClick={handleNameClick}
                  />
                ))}
              </div>
            </>
          )}
        </div>

        {/* Col 2: Alertas (25%) */}
        <div className="alerts-panel">
          <div className="alerts-panel-header">
            <span className="alerts-panel-title" onClick={handleAnalysisClick} style={{ cursor: "default", userSelect: "none" }}>Análisis · 24h</span>
            {loadingAlerts && <span className="alerts-spinner">↻</span>}
            {checkedLabel && !loadingAlerts && (
              <span className="alerts-checked-at">{checkedLabel}</span>
            )}
          </div>
          {alerts.length === 0 && !loadingAlerts && (
            <div className="alerts-empty">
              <div className="alerts-empty-icon">✓</div>
              <div>Sin caídas detectadas</div>
              <div className="alerts-empty-sub">Se buscan ausencias ≥ 4h con recuperación posterior</div>
            </div>
          )}
          <div className="alerts-list">
            {alerts.map(a => (
              <AlertCard key={`${a.node_id}-${a.gap_start_ts}`} alert={a} />
            ))}
          </div>
        </div>

        {/* Col 3: Localidades (25%) */}
        <LocalitiesPanel localities={localities} loading={loadingLoc} onTitleClick={handleLocalidadesClick} />

      </div>
    </div>

    {showVisits && <VisitsModal onClose={() => setShowVisits(false)} initialSection={visitsInitialSection} />}
    </>
  );
}
