import type { LiveMeshEvent, EvidenceTier } from "../types";

interface Props {
  events: LiveMeshEvent[]; // más reciente primero
}

const PORTNUM_ICON: Record<string, string> = {
  TEXT_MESSAGE_APP: "💬",
  POSITION_APP: "📍",
  NODEINFO_APP: "🪪",
  NODE_STATUS_APP: "🪪",
  TELEMETRY_APP: "📊",
  NEIGHBORINFO_APP: "🔗",
  TRACEROUTE_APP: "🧭",
  DETECTION_SENSOR_APP: "🚨",
  PAXCOUNTER_APP: "👥",
  ENCRYPTED: "🔒",
};

function portnumIcon(portnum: string): string {
  return PORTNUM_ICON[portnum] ?? "📦";
}

const TIER_LABEL: Record<EvidenceTier, string> = {
  direct: "directo",
  known_route: "ruta conocida",
  neighbor: "vecino",
  inferred: "inferido",
  speculated: "estimado (terreno)",
  unknown: "desconocido",
};

const TIER_DOT: Record<EvidenceTier, string> = {
  direct: "🟢",
  known_route: "🔵",
  neighbor: "🟡",
  inferred: "⚫",
  speculated: "🟣",
  unknown: "⚪",
};

function hopArrow(event: LiveMeshEvent): string {
  if (event.hops_consumed == null) return "";
  return event.hops_consumed === 0 ? "→" : `${event.hops_consumed}→`;
}

export default function MeshLiveEventLog({ events }: Props) {
  return (
    <div className="mesh-live-log">
      {events.length === 0 ? (
        <div className="rank-empty">Esperando actividad…</div>
      ) : (
        events.map((ev) => (
          <div key={ev.id} className="mesh-live-log-row">
            <span className="mesh-live-log-icon" title={ev.portnum}>{portnumIcon(ev.portnum)}</span>
            <span className="mesh-live-log-hops">{hopArrow(ev)}</span>
            <span className="mesh-live-log-node">{ev.short_name || ev.node_id}</span>
            <span className="mesh-live-log-tier" title={TIER_LABEL[ev.evidence_tier]}>
              {TIER_DOT[ev.evidence_tier]}
            </span>
            {ev.via_mqtt && <span className="mesh-live-log-mqtt" title="Pasó por un gateway MQTT de otro nodo, en algún salto anterior">MQTT</span>}
            <span className="mesh-live-log-time">
              {new Date(ev.ts * 1000).toLocaleTimeString("es-AR", { hour: "2-digit", minute: "2-digit", second: "2-digit" })}
            </span>
          </div>
        ))
      )}
    </div>
  );
}
