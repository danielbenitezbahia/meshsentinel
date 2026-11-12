import { useEffect, useRef } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import "leaflet.heat";
import type { LiveMeshEvent } from "../types";
import { snrToColor } from "../mapVisuals";
import { useMapTheme } from "../useMapTheme";
import MapThemeToggle from "./MapThemeToggle";

// Un evento con su línea ya resuelta: path[0] es siempre la posición del
// nodo origen, seguido de los nodos intermedios conocidos (si los hay).
// Para "direct"/"known_route"/"inferred" el mapa agrega la posición del BBS
// al final; para "neighbor" la línea termina en el último punto de path tal
// cual (no llega al BBS, porque no representa el camino de este paquete
// sino una adyacencia reportada entre esos dos nodos). "unknown" nunca
// dibuja línea, sea cual sea el contenido de path.
//
// Todo lo que llega acá es tráfico genuinamente en vivo -- MeshLiveView ya
// no hace backfill al entrar a "En vivo" (ver el efecto de sondeo ahí:
// descarta el primer sondeo entero, solo lo usa para fijar el cursor), así
// que no hace falta distinguir "recién llegado" de "ya estaba" en este
// componente.
export type ResolvedLiveEvent = LiveMeshEvent & {
  path: { lat: number; lon: number }[];
};

export interface KnownLiveNode {
  node_id: string;
  short_name: string;
  long_name: string;
  lat: number;
  lon: number;
}

// Pulso periódico tenue sobre el último known_path cacheado de un nodo
// todavía activo (ver HEARTBEAT_INTERVAL_MS en MeshLiveView.tsx) -- a
// diferencia de ResolvedLiveEvent, no corresponde a un paquete puntual
// real, por eso se dibuja con un estilo bien distinto (sin partícula
// viajando, sin pulso grande de relay) para no hacerse pasar por tráfico
// en vivo. path[0] es el origen, sin el BBS (se agrega igual que el resto).
export interface Heartbeat {
  nodeId: string;
  path: { lat: number; lon: number }[];
}

export type HeatmapMode = "off" | "density" | "activity";

interface Props {
  events: ResolvedLiveEvent[];
  knownNodes: KnownLiveNode[];
  heatmapMode: HeatmapMode;
  bbsLat: number;
  bbsLon: number;
  onSelectNode?: (nodeId: string) => void;
  heartbeats?: Heartbeat[];
}

const PULSE_DURATION_MS = 2600;
const RELAY_PULSE_DURATION_MS = 2900;
const HEARTBEAT_PULSE_DURATION_MS = 3200;
const LINE_FADE_TOTAL_MS = 3200;
const LINE_FADE_STEPS = 6;
const PARTICLE_TRAVEL_MS = 1100;
const PARTICLE_STEP_MS = 35;
const ACTIVITY_HEATMAP_WINDOW_MS = 10 * 60 * 1000;

interface TierLineStyle {
  dash?: string;
  haloWeight: number;
  coreWeight: number;
  baseOpacity: number;
  extendToBbs: boolean;
}

function tierLineStyle(tier: LiveMeshEvent["evidence_tier"]): TierLineStyle | null {
  switch (tier) {
    case "direct":
      return { haloWeight: 7, coreWeight: 2.5, baseOpacity: 0.9, extendToBbs: true };
    case "known_route":
      return { haloWeight: 6, coreWeight: 2, baseOpacity: 0.8, extendToBbs: true };
    case "neighbor":
      // También llega hasta el BBS -- el tramo relay->BBS es un hecho
      // confirmado (el propio paquete dice que ESE nodo hizo la última
      // retransmisión que el BBS escuchó), lo único incierto es el tramo
      // origen->relay cuando hubo más de un salto (puede haber otro
      // repetidor escondido ahí) -- por eso sigue punteado, pero no hay
      // motivo para cortar la línea antes del BBS si ese tramo sí es real.
      return { dash: "6 6", haloWeight: 5, coreWeight: 1.5, baseOpacity: 0.55, extendToBbs: true };
    case "inferred":
      // El único salto completo (origen->relay->BBS, por eso extendToBbs)
      // pero el relay es una SUPOSICIÓN a partir del grafo de vecinos, no
      // algo que el propio paquete reportó -- punteado mucho más fino y
      // tenue que "neighbor" a propósito, para que a simple vista se note
      // que es la evidencia más débil de las que sí dibujan línea.
      return { dash: "2 9", haloWeight: 4, coreWeight: 1, baseOpacity: 0.35, extendToBbs: true };
    case "speculated":
      // El nivel más débil de todos los que dibujan algo -- conocimiento
      // del terreno a mano del operador (curated_relay_hints.py), ni
      // siquiera automático. A diferencia de TODOS los tiers de arriba,
      // extendToBbs es false: solo se afirma "este nodo suele entrar por
      // acá", nunca "este es el camino completo hasta el BBS" (puede haber
      // más saltos desconocidos después del relay curado). Color propio
      // (gris violáceo) además de opacidad baja, para que no se confunda
      // ni de lejos con una línea coloreada por SNR real.
      return { dash: "2 10", haloWeight: 3, coreWeight: 1, baseOpacity: 0.3, extendToBbs: false };
    default:
      return null; // unknown: sin evidencia suficiente, no se dibuja línea
  }
}

// Estilo fijo para el heartbeat (ver Heartbeat arriba) -- no varía por
// evidence_tier porque no es un evento puntual, es "sabemos que este
// camino sigue siendo válido". Bien por debajo de "inferred" (la línea más
// débil de las que sí dibujan) en opacidad y grosor, para que de un
// vistazo se note que NO es tráfico real recién llegado.
const HEARTBEAT_LINE_STYLE: TierLineStyle = { haloWeight: 0, coreWeight: 1, baseOpacity: 0.22, extendToBbs: true };
const HEARTBEAT_COLOR = "#4fc3f7";
// Morado apagado, deliberadamente ajeno a la paleta de snrToColor (verde/
// amarillo/naranja/rojo/celeste) y al celeste del heartbeat -- "speculated"
// nunca tiene que poder confundirse con una línea coloreada por SNR real.
const SPECULATED_COLOR = "#9575cd";

function fadeAndRemove(layers: L.Path[], totalMs: number, steps: number) {
  const baseOpacities = layers.map((l) => l.options.opacity ?? 1);
  let step = 0;
  const interval = setInterval(() => {
    step++;
    const factor = Math.max(0, 1 - step / steps);
    layers.forEach((l, i) => l.setStyle({ opacity: baseOpacities[i] * factor }));
    if (step >= steps) {
      clearInterval(interval);
      layers.forEach((l) => l.remove());
    }
  }, totalMs / steps);
}

// El punto en sí queda coloreado por SNR (--pulse-color), pero la onda
// expansiva (.mesh-live-pulse-ring) es siempre verde fija -- pedido
// explícito para que contraste con el heatmap (que ya usa azul/naranja/
// amarillo/rojo) en vez de mezclarse con él, mismo look que las capturas
// de referencia de MeshCore.
function spawnPulse(layer: L.LayerGroup, lat: number, lon: number, color: string) {
  const icon = L.divIcon({
    className: "",
    html: `<div class="mesh-live-pulse" style="--pulse-color:${color}"><span class="mesh-live-pulse-ring"></span></div>`,
    iconSize: [0, 0],
    iconAnchor: [0, 0],
  });
  const marker = L.marker([lat, lon], { icon, interactive: false, keyboard: false }).addTo(layer);
  setTimeout(() => marker.remove(), PULSE_DURATION_MS);
}

// Pulso del heartbeat (ver Heartbeat arriba) -- deliberadamente más chico y
// sin anillo expansivo ni color por SNR (no hay un paquete puntual del que
// sacar ese dato), solo un punto tenue que se desvanece, para que no se
// confunda con spawnPulse/spawnRelayPulse (esos sí son tráfico real).
function spawnHeartbeatPulse(layer: L.LayerGroup, lat: number, lon: number) {
  const icon = L.divIcon({
    className: "",
    html: `<div class="mesh-live-heartbeat-pulse"></div>`,
    iconSize: [0, 0],
    iconAnchor: [0, 0],
  });
  const marker = L.marker([lat, lon], { icon, interactive: false, keyboard: false }).addTo(layer);
  setTimeout(() => marker.remove(), HEARTBEAT_PULSE_DURATION_MS);
}

// Mismo pulso pero más grande/marcado -- en el nodo que REENVÍA un paquete
// ajeno, no en el que lo originó (ver mesh-live-pulse-relay en App.css).
function spawnRelayPulse(layer: L.LayerGroup, lat: number, lon: number, color: string) {
  const icon = L.divIcon({
    className: "",
    html: `<div class="mesh-live-pulse mesh-live-pulse-relay" style="--pulse-color:${color}"><span class="mesh-live-pulse-ring"></span></div>`,
    iconSize: [0, 0],
    iconAnchor: [0, 0],
  });
  const marker = L.marker([lat, lon], { icon, interactive: false, keyboard: false }).addTo(layer);
  setTimeout(() => marker.remove(), RELAY_PULSE_DURATION_MS);
}

function spawnLine(layer: L.LayerGroup, points: [number, number][], color: string, style: TierLineStyle) {
  if (points.length < 2) return;
  const common = { color, dashArray: style.dash };
  const halo = L.polyline(points, { ...common, weight: style.haloWeight, opacity: style.baseOpacity * 0.3 }).addTo(layer);
  const core = L.polyline(points, { ...common, weight: style.coreWeight, opacity: style.baseOpacity }).addTo(layer);
  fadeAndRemove([halo, core], LINE_FADE_TOTAL_MS, LINE_FADE_STEPS);
}

// Reparte el tiempo de animación en partes IGUALES por tramo, no
// proporcional a la distancia geográfica real entre esos dos puntos.
// Importante con known_path/relay multi-salto: el último tramo (relay->BBS)
// suele ser mucho más corto en km reales que el primero (ej. Estomba está
// a ~1km del BBS, contra 30-100km del nodo de origen) -- repartiendo por
// distancia real ese tramo final le tocaría una fracción de pocos
// milisegundos, imperceptible, dando la falsa sensación de que "nunca sale
// nada" del relay aunque el dato y el dibujo de la línea sí estén bien.
function pointAlongPath(points: [number, number][], t: number): [number, number] {
  const segments = points.length - 1;
  const scaled = Math.min(t, 1) * segments;
  const segIdx = Math.min(Math.floor(scaled), segments - 1);
  const frac = scaled - segIdx;
  const [lat1, lon1] = points[segIdx];
  const [lat2, lon2] = points[segIdx + 1];
  return [lat1 + (lat2 - lat1) * frac, lon1 + (lon2 - lon1) * frac];
}

// Partícula brillante que recorre la línea de punta a punta -- el paquete
// "viajando" de un nodo a otro, separado del halo estático de spawnLine
// (que queda de fondo un rato más y se va apagando solo).
function spawnTravelingParticle(layer: L.LayerGroup, points: [number, number][], color: string) {
  if (points.length < 2) return;

  const icon = L.divIcon({
    className: "",
    html: `<div class="mesh-live-particle" style="--particle-color:${color}"></div>`,
    iconSize: [0, 0],
    iconAnchor: [0, 0],
  });
  const marker = L.marker(points[0], { icon, interactive: false, keyboard: false }).addTo(layer);

  const steps = Math.round(PARTICLE_TRAVEL_MS / PARTICLE_STEP_MS);
  let step = 0;
  const interval = setInterval(() => {
    step++;
    const t = Math.min(1, step / steps);
    marker.setLatLng(pointAlongPath(points, t));
    if (t >= 1) {
      clearInterval(interval);
      marker.remove();
    }
  }, PARTICLE_STEP_MS);
}

export default function MeshLiveMap({ events, knownNodes, heatmapMode, bbsLat, bbsLon, onSelectNode, heartbeats }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<L.Map | null>(null);
  const nodesLayerRef = useRef<L.LayerGroup | null>(null);
  const pulsesLayerRef = useRef<L.LayerGroup | null>(null);
  const linesLayerRef = useRef<L.LayerGroup | null>(null);
  const particlesLayerRef = useRef<L.LayerGroup | null>(null);
  const heatLayerRef = useRef<L.HeatLayer | null>(null);
  // Set de ids ya animados, no un simple "máximo visto hasta ahora": el
  // replay se pre-genera entero al cargar la página y le toca ids más bajos
  // que los que ya emitió el modo en vivo mientras tanto, así que un corte
  // por "id > máximo" descartaba todo evento de replay después de haber
  // usado el modo en vivo. Con un Set, un id nuevo se anima sin importar si
  // es mayor o menor a uno ya visto.
  const animatedIdsRef = useRef<Set<number>>(new Set());
  const activityBufferRef = useRef<{ lat: number; lon: number; ts: number }[]>([]);
  const [theme] = useMapTheme();

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;
    const map = L.map(containerRef.current, { center: [bbsLat, bbsLon], zoom: 10 });
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
      maxZoom: 19,
    }).addTo(map);

    L.circleMarker([bbsLat, bbsLon], {
      radius: 8, color: "#fff", weight: 2, fillColor: "#e91e63", fillOpacity: 1,
    }).bindTooltip("Sentinel BBS", { direction: "top" }).addTo(map);

    nodesLayerRef.current = L.layerGroup().addTo(map);
    linesLayerRef.current = L.layerGroup().addTo(map);
    pulsesLayerRef.current = L.layerGroup().addTo(map);
    particlesLayerRef.current = L.layerGroup().addTo(map);
    mapRef.current = map;

    return () => {
      map.remove();
      mapRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Dots estáticos por nodo conocido (contexto visual, no son eventos) --
  // clickeables para abrir el mismo NodePanel que el mapa clásico (ver
  // onSelectNode, pasado desde MeshLiveView).
  useEffect(() => {
    const layer = nodesLayerRef.current;
    if (!layer) return;
    layer.clearLayers();
    for (const n of knownNodes) {
      const marker = L.circleMarker([n.lat, n.lon], {
        radius: 4, color: "#fff", weight: 1, fillColor: "#546e7a", fillOpacity: 0.85,
      }).bindTooltip(`${n.long_name}`, { direction: "top" }).addTo(layer);
      if (onSelectNode) {
        marker.on("click", () => onSelectNode(n.node_id));
      }
    }
  }, [knownNodes, onSelectNode]);

  // Heatmap: "density" = posición de nodos conocidos (peso fijo), "activity"
  // = eventos recientes (ventana rodante), "off" = sin capa.
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;

    if (heatLayerRef.current) {
      heatLayerRef.current.remove();
      heatLayerRef.current = null;
    }
    if (heatmapMode === "off") return;

    const points: [number, number, number][] =
      heatmapMode === "density"
        ? knownNodes.map((n) => [n.lat, n.lon, 1])
        : activityBufferRef.current.map((p) => [p.lat, p.lon, 1]);

    heatLayerRef.current = L.heatLayer(points, { radius: 30, blur: 25, maxZoom: 14 }).addTo(map);
  }, [heatmapMode, knownNodes, events]);

  // Eventos nuevos -> pulso + línea (solo los que todavía no se animaron).
  useEffect(() => {
    const map = mapRef.current;
    const pulsesLayer = pulsesLayerRef.current;
    const linesLayer = linesLayerRef.current;
    const particlesLayer = particlesLayerRef.current;
    if (!map || !pulsesLayer || !linesLayer || !particlesLayer) return;

    if (events.length === 0) {
      // El historial se reseteó (cambio de modo, de día de replay, etc.) --
      // se limpia el set para que no quede pesando ids de una sesión
      // anterior sin ningún propósito.
      animatedIdsRef.current.clear();
    }

    const fresh = events.filter((e) => !animatedIdsRef.current.has(e.id));
    if (fresh.length === 0) return;
    for (const e of fresh) animatedIdsRef.current.add(e.id);

    const now = Date.now();
    for (const ev of fresh) {
      if (ev.lat == null || ev.lon == null) continue;

      const color = snrToColor(ev.rx_snr);
      spawnPulse(pulsesLayer, ev.lat, ev.lon, color);

      const style = tierLineStyle(ev.evidence_tier);
      if (style && ev.path.length > 0) {
        const pts: [number, number][] = ev.path.map((p) => [p.lat, p.lon]);
        if (style.extendToBbs) pts.push([bbsLat, bbsLon]);
        // "speculated" usa su propio color fijo para la línea (no el de
        // SNR real) -- el pulso de origen sigue coloreado por SNR porque
        // ESE dato sí es real (la recepción del paquete), lo especulativo
        // es solo el camino, no que el paquete haya llegado.
        const lineColor = ev.evidence_tier === "speculated" ? SPECULATED_COLOR : color;
        spawnLine(linesLayer, pts, lineColor, style);

        // Ni partícula viajando ni pulso grande de relay en "speculated"
        // -- ambos leen como "esto pasó de verdad, en este orden", y acá
        // no hay evidencia de ningún paquete puntual, solo una pista de
        // topología general (curated_relay_hints.py). La línea tenue ya
        // comunica "estimado" sin vendrselo con más confianza visual.
        if (ev.evidence_tier !== "speculated") {
          spawnTravelingParticle(particlesLayer, pts, lineColor);
        }

        // Pulso propio en cada relay del camino (ev.path[1..]: con
        // known_path multi-salto puede ser más de uno) -- la línea pasando
        // por ahí puede ser fácil de pasar por alto; un pulso en el nodo
        // mismo es una señal mucho más directa de "este nodo está
        // repitiendo tráfico". Delay creciente por salto para sugerir el
        // orden real "llega, después repite" a lo largo de la cadena.
        // En "inferred"/"speculated" el relay es una suposición (grafo de
        // vecinos o conocimiento del terreno, no el paquete) -- se queda
        // con el pulso chico normal, no el grande con anillo blanco, para
        // no venderla con la misma confianza visual que un relay
        // confirmado.
        if (ev.evidence_tier !== "inferred" && ev.evidence_tier !== "speculated") {
          for (let i = 1; i < ev.path.length; i++) {
            const relay = ev.path[i];
            setTimeout(() => spawnRelayPulse(pulsesLayer, relay.lat, relay.lon, color), 250 * i);
          }
        }
      }

      activityBufferRef.current.push({ lat: ev.lat, lon: ev.lon, ts: now });
    }
    activityBufferRef.current = activityBufferRef.current.filter((p) => now - p.ts <= ACTIVITY_HEATMAP_WINDOW_MS);
  }, [events, bbsLat, bbsLon]);

  // Heartbeat (ver Heartbeat arriba) -- a diferencia del efecto de eventos
  // de arriba, re-dibuja TODO lo que venga en heartbeats en cada cambio
  // (no hay "ya animado" que filtrar): MeshLiveView ya recalcula esta lista
  // una vez por minuto nomás, así que cada cambio de la prop es
  // directamente un tick nuevo que vale la pena mostrar.
  useEffect(() => {
    const pulsesLayer = pulsesLayerRef.current;
    const linesLayer = linesLayerRef.current;
    if (!pulsesLayer || !linesLayer || !heartbeats || heartbeats.length === 0) return;

    for (const hb of heartbeats) {
      if (hb.path.length === 0) continue;
      const origin = hb.path[0];
      spawnHeartbeatPulse(pulsesLayer, origin.lat, origin.lon);
      const pts: [number, number][] = hb.path.map((p): [number, number] => [p.lat, p.lon]);
      pts.push([bbsLat, bbsLon]);
      spawnLine(linesLayer, pts, HEARTBEAT_COLOR, HEARTBEAT_LINE_STYLE);
    }
  }, [heartbeats, bbsLat, bbsLon]);

  return (
    <div
      className={theme === "dark" ? "map-root-dark" : undefined}
      style={{ width: "100%", height: "100%", position: "relative" }}
    >
      <div ref={containerRef} style={{ width: "100%", height: "100%" }} />
      <MapThemeToggle />
    </div>
  );
}
