import { useEffect, useRef } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import "leaflet.heat";
import type { TropocastLocation } from "../types";
import { useMapTheme } from "../useMapTheme";
import MapThemeToggle from "./MapThemeToggle";

interface Props {
  locations: TropocastLocation[];
  offsetHour: number | null;
}

const DEFAULT_CENTER: [number, number] = [-38.72, -62.27];

// Escala real de Tropocast (radio.scale de la respuesta de la API), misma
// que usa tropocast_service.py del lado del BBS -- no inventada acá.
const LEVEL_SCALE: [string, number][] = [
  ["normal", 0],
  ["slightly_enhanced", 37],
  ["enhanced", 65],
  ["strongly_enhanced", 80],
  ["very_strongly_enhanced", 88],
];

const LEVEL_LABEL: Record<string, string> = {
  normal: "Normales",
  slightly_enhanced: "Ligeramente elevadas",
  enhanced: "Elevadas",
  strongly_enhanced: "Muy elevadas",
  very_strongly_enhanced: "Excepcionalmente elevadas",
};

// Paleta del mapa real de tropocast.eu (violeta/azul = débil -> verde/
// amarillo = moderado -> naranja/rojo = fuerte -> rosa = muy fuerte, escala
// Index/100) -- reemplaza la YlOrRd que se usaba antes acá, para que esto
// se vea lo más parecido posible a la fuente original. Formato de gradiente
// de L.heatLayer: claves 0..1 (fracción de "max"), no 0..100.
const HEAT_GRADIENT: Record<number, string> = {
  0.0: "#5b21b6", // violeta -- débil
  0.2: "#2563eb", // azul
  0.4: "#16a34a", // verde
  0.55: "#eab308", // amarillo -- moderado
  0.7: "#f97316", // naranja
  0.85: "#dc2626", // rojo -- fuerte
  1.0: "#ec4899", // rosa -- muy fuerte
};

function levelAtScore(score: number): string {
  let level = LEVEL_SCALE[0][0];
  for (const [code, min] of LEVEL_SCALE) if (score >= min) level = code;
  return level;
}

// Metros por pixel en Web Mercator a una latitud/zoom dados -- para que el
// radio de mezcla de la mancha de calor se corresponda con una distancia
// real en km, no un número de pixeles fijo que no significa nada
// geográficamente. Se recalcula en cada zoom (ver "zoomend" más abajo).
function metersPerPixel(lat: number, zoom: number): number {
  return (156543.03392 * Math.cos((lat * Math.PI) / 180)) / Math.pow(2, zoom);
}

// Radio de mezcla entre puntos -- NO es el radius_km de cada sector
// (eso ya no se usa para dibujar, ver más abajo), es cuánto se funden
// entre sí los puntos cercanos para que lean como una sola superficie
// continua en vez de manchas aisladas por ciudad. Bahía Blanca/Monte
// Hermoso/Tres Arroyos están a 80-150km entre sí -- con esto se solapan
// y se leen como una sola región; Viedma y Mar del Plata, más lejos del
// resto, quedan como su propio degradé suave en vez de un círculo duro.
const BLEND_RADIUS_KM = 140;

export default function PropagationMap({ locations, offsetHour }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<L.Map | null>(null);
  const markersLayerRef = useRef<L.LayerGroup | null>(null);
  const heatRef = useRef<L.HeatLayer | null>(null);
  const fittedRef = useRef(false);
  const [theme] = useMapTheme();

  useEffect(() => {
    if (!containerRef.current || mapRef.current) return;
    const map = L.map(containerRef.current, { center: DEFAULT_CENTER, zoom: 8 });
    mapRef.current = map;
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
      maxZoom: 19,
    }).addTo(map);
    markersLayerRef.current = L.layerGroup().addTo(map);
    return () => {
      map.remove();
      mapRef.current = null;
    };
  }, []);

  useEffect(() => {
    const map = mapRef.current;
    const markersLayer = markersLayerRef.current;
    if (!map || !markersLayer) return;

    const draw = () => {
      markersLayer.clearLayers();
      if (locations.length === 0) {
        heatRef.current?.remove();
        heatRef.current = null;
        return;
      }

      // Todas las ubicaciones entran a la MISMA superficie (incluida
      // "General", el punto de 700km centrado en Tres Picos) -- antes
      // "General" quedaba afuera y cada sector se dibujaba como su propia
      // mancha separada, que es justamente lo que se pidió sacar: no hay
      // fronteras por ciudad, es una sola superficie continua sobre el
      // radio que ya tenemos establecido, como el mapa real de
      // tropocast.eu (que tampoco corta por localidad).
      const points: [number, number, number][] = [];
      for (const loc of locations) {
        const frame = offsetHour == null
          ? loc.frames[0]
          : loc.frames.find((f) => f.offset_hour === offsetHour);
        if (!frame) continue;

        points.push([loc.lat, loc.lon, Math.max(frame.score, 1)]);

        const level = levelAtScore(frame.score);
        const lines = [
          `<b>${loc.name}</b>`,
          `${LEVEL_LABEL[level]} (${frame.score}/100)`,
          `Cobertura: ${frame.coverage_percent.toFixed(1)}%`,
          frame.local_time ? frame.local_time : frame.valid_at,
        ];
        L.circleMarker([loc.lat, loc.lon], {
          radius: 14, opacity: 0, fillOpacity: 0, interactive: true,
        })
          .bindTooltip(lines.join("<br>"), { direction: "top" })
          .addTo(markersLayer);
      }
      if (points.length === 0) return;

      const mpp = metersPerPixel(DEFAULT_CENTER[0], map.getZoom());
      const radiusPx = Math.max(30, (BLEND_RADIUS_KM * 1000) / mpp);
      // maxZoom acá NO es un límite de zoom del mapa -- leaflet.heat lo usa
      // para escalar la intensidad de cada punto según qué tan lejos está
      // el zoom actual de maxZoom (pensado para mapas de densidad de
      // eventos, "más zoom = cada punto individual pesa menos"). Nuestro
      // score YA es un valor absoluto 0-100, no una cantidad de eventos --
      // sin fijar maxZoom = zoom actual en cada redraw, esa escala aplasta
      // el score real a un número cercano a 0 y todos los horarios
      // terminan pareciendo el mismo color apagado.
      const options = {
        radius: radiusPx, blur: radiusPx * 0.7, max: 100, minOpacity: 0.2,
        gradient: HEAT_GRADIENT, maxZoom: map.getZoom(),
      };

      if (!heatRef.current) {
        heatRef.current = L.heatLayer(points, options).addTo(map);
      } else {
        heatRef.current.setOptions(options);
        heatRef.current.setLatLngs(points);
      }

      if (!fittedRef.current) {
        fittedRef.current = true;
        const bounds = L.latLngBounds(locations.map((l) => [l.lat, l.lon] as [number, number]));
        map.fitBounds(bounds, { padding: [40, 40] });
      }
    };

    draw();
    // El radio de mezcla está en pixeles de pantalla (ver metersPerPixel)
    // -- sin volver a dibujar en cada zoom, dejaría de corresponder a
    // BLEND_RADIUS_KM apenas alguien hace zoom.
    map.on("zoomend", draw);
    return () => { map.off("zoomend", draw); };
  }, [locations, offsetHour]);

  return (
    <div
      className={theme === "dark" ? "map-root-dark" : undefined}
      style={{ width: "100%", height: "100%", position: "relative" }}
    >
      <div ref={containerRef} style={{ width: "100%", height: "100%" }} />
      <MapThemeToggle />
      {locations.length === 0 && (
        <div style={{
          position: "absolute", top: "50%", left: "50%",
          transform: "translate(-50%, -50%)",
          color: "#546e7a", fontSize: 13, textAlign: "center", pointerEvents: "none",
        }}>
          Sin pronóstico guardado todavía
        </div>
      )}
      {locations.length > 0 && (
        <div className="propagation-legend">
          <div className="propagation-legend-title">Potencial de propagación</div>
          <div className="propagation-legend-bar" />
          <div className="propagation-legend-labels">
            <span>Débil</span>
            <span>Muy fuerte</span>
          </div>
        </div>
      )}
    </div>
  );
}
