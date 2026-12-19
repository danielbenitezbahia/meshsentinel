import { useState, useEffect, useCallback, useRef, lazy, Suspense } from "react";
import { createPortal } from "react-dom";
import { Routes, Route, NavLink, Navigate } from "react-router-dom";
import { fetchGraph, logContactClick } from "./api";
import type { MeshNode, MeshEdge, GraphFreshness } from "./types";
import MapView from "./components/MapView";
import NodePanel from "./components/NodePanel";
import TrackView from "./components/TrackView";
import StatsView from "./components/StatsView";
import MeshWarsView from "./components/MeshWarsView";
import ActivityView from "./components/ActivityView";
import AlertasView from "./components/AlertasView";
import { useFloatingTogglePosition, useFloatingTopRight } from "./useFloatingTogglePosition";
import { isHiddenFromMap, computeSuspectNodeIds } from "./mapVisuals";
import "./App.css";

// MapLibre GL pesa bastante (WebGL) — carga diferida para no inflar el
// bundle de las pestañas que no lo necesitan.
const Mesh3DView = lazy(() => import("./components/Mesh3DView"));

// Carga diferida también para no pesar en el resto de la app.
const MeshLiveView = lazy(() => import("./components/MeshLiveView"));

// /mesh arranca mostrando el mapa en vivo por default, con un toggle para
// volver al mapa clásico (MeshTab, que internamente conserva su propio
// toggle 2D/3D tal cual estaba).
//
// En "live" el botón vive DENTRO de la propia topbar de MeshLiveView (ver
// mesh-live-switch-btn ahí y en App.css) -- no flotante: un offset fijo en
// píxeles no podía garantizar no pisar ni los controles propios de esa
// topbar (selector de heatmap, En vivo/Replay) ni el panel "Log de
// eventos" que arranca apenas termina esa topbar (MESH_LIVE_BODY es un
// grid de ancho completo, sin hueco libre ahí abajo) -- confirmado pisando
// "Log de eventos" en captura real. Adentro del flujo normal, el propio
// flexbox de la topbar lo acomoda sin superponerlo con nada.
//
// En "classic" sigue siendo flotante (portal a document.body +
// position:fixed, ver btn-view-toggle en App.css -- un position:absolute
// al lado del canvas WebGL de Mesh3DView queda tapado por el canvas en
// algunos navegadores salvo mientras se redibuja activamente), a la
// derecha con offset +110 vía useFloatingTopRight -- ese offset ya deja
// libre tanto el menú de nodos (a la izquierda) como el toggle interno
// 2D/3D (más abajo, porque ese se mide desde después de la topbar propia
// de MeshView).
function MeshRoute() {
  // Clásico por default por ahora (pedido explícito) -- en vivo sigue
  // existiendo, accesible con el mismo toggle, solo no es lo primero que se
  // ve al entrar a /mesh.
  const [mode, setMode] = useState<"live" | "classic">("classic");
  const containerRef = useRef<HTMLDivElement>(null);
  const togglePos = useFloatingTopRight(containerRef, 110);

  return (
    <div ref={containerRef} style={{ flex: 1, display: "flex", flexDirection: "column", overflow: "hidden", minHeight: 0 }}>
      {mode === "live" ? (
        <Suspense fallback={<div className="app-loading">Cargando mapa en vivo…</div>}>
          <MeshLiveView onSwitchToClassic={() => setMode("classic")} />
        </Suspense>
      ) : (
        <MeshTab />
      )}
      {mode === "classic" && createPortal(
        <button
          className="btn-view-toggle"
          style={{ top: togglePos.top, right: togglePos.right }}
          onClick={() => setMode("live")}
        >
          📡 Volver a En vivo
        </button>,
        document.body
      )}
    </div>
  );
}

function MeshTab() {
  const [view3D, setView3D] = useState(false);

  if (view3D) {
    return (
      <Suspense fallback={<div className="app-loading">Cargando mapa 3D…</div>}>
        <Mesh3DView onSwitchTo2D={() => setView3D(false)} />
      </Suspense>
    );
  }
  return <MeshView onSwitchTo3D={() => setView3D(true)} />;
}

function MeshView({ onSwitchTo3D }: { onSwitchTo3D: () => void }) {
  const [nodes, setNodes] = useState<MeshNode[]>([]);
  const [edges, setEdges] = useState<MeshEdge[]>([]);
  const [freshness, setFreshness] = useState<GraphFreshness | null>(null);
  const [selectedId, setSelectedId] = useState<string>("");
  const [selectedNode, setSelectedNode] = useState<MeshNode | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const graphAreaRef = useRef<HTMLDivElement>(null);
  const togglePos = useFloatingTogglePosition(graphAreaRef);

  const loadGraph = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await fetchGraph();
      setNodes(data.nodes);
      setEdges(data.edges);
      setFreshness(data.graph_freshness);
    } catch (e) {
      setError(`Error cargando datos: ${e}`);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { loadGraph(); }, [loadGraph]);

  const suspectIds = computeSuspectNodeIds(nodes, edges);
  const filtered = nodes.filter((n) => {
    if (isHiddenFromMap(n.short_name, n.long_name) || suspectIds.has(n.node_id)) return false;
    const q = search.toLowerCase();
    return (
      n.node_id.includes(q) ||
      (n.short_name ?? "").toLowerCase().includes(q) ||
      (n.long_name ?? "").toLowerCase().includes(q)
    );
  });

  const closeSidebar = () => setSidebarOpen(false);
  const selectNode = (id: string) => {
    setSelectedId(id);
    setSelectedNode(nodes.find(n => n.node_id === id) ?? null);
    closeSidebar();
  };

  return (
    <div className="app">
      {/* Backdrop mobile */}
      {sidebarOpen && <div className="sidebar-backdrop" onClick={closeSidebar} />}

      <aside className={`sidebar${sidebarOpen ? " sidebar-open" : ""}`}>
        <div className="sidebar-header">
          <div className="sidebar-sub">{nodes.length} nodos · {edges.length} links</div>
        </div>
        <input
          className="search"
          placeholder="Buscar nodo..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <div className="node-list">
          {filtered.map((n) => {
            const fresh = n.last_seen_mins_ago != null && n.last_seen_mins_ago < 60;
            const active = n.node_id === selectedId;
            return (
              <div
                key={n.node_id}
                className={`node-item ${active ? "active" : ""}`}
                onClick={() => selectNode(n.node_id)}
              >
                <span className={`dot ${fresh ? "fresh" : "stale"}`} />
                <div className="node-item-info">
                  <span className="node-item-name">{n.short_name || n.node_id}</span>
                  <span className="node-item-detail">
                    {n.hops_from_bbs != null ? `${n.hops_from_bbs} hops` : ""}
                    {n.snr_from_bbs != null ? ` · ${n.snr_from_bbs}dB` : ""}
                  </span>
                </div>
                <span className="node-item-pkts">{n.neighbor_count}v</span>
              </div>
            );
          })}
        </div>
      </aside>

      <main className="main">
        <div className="topbar">
          <button className="btn-sidebar-toggle" onClick={() => setSidebarOpen(o => !o)}>☰</button>
          <div className="topbar-left">
            {freshness && freshness.total_links > 0 ? (
              <span className="freshness">
                {freshness.total_links} links · más reciente {freshness.newest_link_mins ?? "?"}min
                {freshness.warning && (
                  <span className="freshness-warn"> ⚠ {freshness.warning}</span>
                )}
              </span>
            ) : (
              <span className="freshness freshness-warn">
                Sin datos de neighborinfo aún — esperá ~15 min tras reiniciar el BBS
              </span>
            )}
          </div>
          <button className="btn-refresh" onClick={loadGraph} disabled={loading}>
            {loading ? "Cargando…" : "↺ Actualizar"}
          </button>
        </div>
        {error && <div className="error-bar">{error}</div>}
        <div className="graph-area" ref={graphAreaRef}>
          <MapView
            nodes={nodes}
            edges={edges}
            selectedId={selectedId}
            onSelectNode={(id) => selectNode(id)}
          />
        </div>
        {createPortal(
          <button
            className="btn-view-toggle"
            style={{ top: togglePos.top, right: togglePos.right }}
            onClick={onSwitchTo3D}
          >
            🧊 Ver en 3D
          </button>,
          document.body
        )}
        {selectedNode && (
          <NodePanel node={selectedNode} onClose={() => { setSelectedId(""); setSelectedNode(null); }} />
        )}
      </main>
    </div>
  );
}

// Punto de contacto -- botón ℹ️ junto a la marca, pensado para resaltar
// (color llamativo + anillo pulsante, mismo lenguaje visual que
// .isolate-toggle-btn más abajo en este archivo) en vez de una pestaña
// nueva en el tabbar, que en mobile ya raspa el límite de espacio (ver
// Tabbar/tabbar-scroll-hint). Datos fijos a mano -- no hay ningún backend
// de "config del sitio" para esto, es solo texto de contacto.
function ContactInfo() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        className="tabbar-info-btn"
        onClick={() => { setOpen(true); logContactClick("info"); }}
        aria-label="Contacto"
        title="Contacto"
      >
        i
      </button>
      {open && (
        <>
          <div className="contact-modal-backdrop" onClick={() => setOpen(false)} />
          <div className="contact-modal" role="dialog" aria-label="Información de contacto">
            <div className="contact-modal-header">
              <span>Contacto</span>
              <button className="contact-modal-close" onClick={() => setOpen(false)} aria-label="Cerrar">✕</button>
            </div>
            <div className="contact-modal-body">
              <div className="contact-modal-name">Daniel Benitez</div>
              <a className="contact-modal-row" href="mailto:daniel.benitez.bahia@gmail.com">
                <span className="contact-modal-icon">📧</span> daniel.benitez.bahia@gmail.com
              </a>
              <a className="contact-modal-row" href="tel:+542916499230">
                <span className="contact-modal-icon">📱</span> +54 291 649-9230
              </a>
              <a
                className="contact-modal-row"
                href="https://www.linkedin.com/in/daniel-benitez-47301944/"
                target="_blank"
                rel="noopener noreferrer"
                onClick={() => logContactClick("linkedin")}
              >
                <span className="contact-modal-icon">💼</span> LinkedIn
              </a>
            </div>
          </div>
        </>
      )}
    </>
  );
}

// En mobile el tabbar scrollea horizontalmente (overflow-x:auto, ver
// App.css) y no entran todas las pestañas -- sin ninguna pista, "MeshWars"
// queda escondido sin que nada sugiera que hay más para el costado. El
// hint (degradé + flechita que pulsa) se basa en medir el propio elemento
// (scrollWidth > clientWidth), no en un breakpoint fijo: en desktop las
// pestañas entran todas y esto nunca se dispara solo, sin necesitar lógica
// aparte para ocultarlo ahí. Se apaga apenas el usuario scrollea una vez
// (ya aprendió que se puede) y no vuelve a aparecer en lo que dure la
// sesión -- queda como estado de React nomás, el nav nunca se desmonta
// mientras se navega entre pestañas.
function Tabbar() {
  const tabbarRef = useRef<HTMLElement>(null);
  const [showScrollHint, setShowScrollHint] = useState(false);
  const [userScrolled, setUserScrolled] = useState(false);

  useEffect(() => {
    const el = tabbarRef.current;
    if (!el) return;

    const check = () => {
      const hasOverflow = el.scrollWidth > el.clientWidth + 1;
      const atEnd = el.scrollLeft + el.clientWidth >= el.scrollWidth - 1;
      setShowScrollHint(hasOverflow && !atEnd);
    };

    check();
    const ro = new ResizeObserver(check);
    ro.observe(el);
    window.addEventListener("resize", check);

    const onScroll = () => {
      setUserScrolled(true);
      check();
    };
    el.addEventListener("scroll", onScroll);

    return () => {
      ro.disconnect();
      window.removeEventListener("resize", check);
      el.removeEventListener("scroll", onScroll);
    };
  }, []);

  return (
    <nav className="tabbar" ref={tabbarRef}>
      <span className="tabbar-brand">Sentinel BBS</span>
      <ContactInfo />
      <NavLink className={({ isActive }) => `tab${isActive ? " tab-active" : ""}`} to="/mesh">Mesh</NavLink>
      <NavLink className={({ isActive }) => `tab${isActive ? " tab-active" : ""}`} to="/trayectorias">Trayectorias</NavLink>
      <NavLink className={({ isActive }) => `tab${isActive ? " tab-active" : ""}`} to="/estadisticas">Estadísticas</NavLink>
      <NavLink className={({ isActive }) => `tab${isActive ? " tab-active" : ""}`} to="/actividad">Actividad</NavLink>
      <NavLink className={({ isActive }) => `tab${isActive ? " tab-active" : ""}`} to="/alertas">Alertas</NavLink>
      <NavLink className={({ isActive }) => `tab${isActive ? " tab-active" : ""}`} to="/meshwars">MeshWars</NavLink>
      {showScrollHint && !userScrolled && (
        <div className="tabbar-scroll-hint" aria-hidden="true">
          <span className="tabbar-scroll-hint-chevron">›</span>
        </div>
      )}
    </nav>
  );
}

export default function App() {
  return (
    <div className="root-layout">
      <Tabbar />

      <Routes>
        <Route path="/" element={<Navigate to="/mesh" replace />} />
        <Route path="/mesh" element={<MeshRoute />} />
        <Route path="/mesh3d" element={<Navigate to="/mesh" replace />} />
        <Route path="/trayectorias" element={<TrackView />} />
        <Route path="/estadisticas" element={<StatsView />} />
        <Route path="/actividad" element={<ActivityView />} />
        <Route path="/alertas" element={<AlertasView />} />
        <Route path="/meshwars" element={<MeshWarsView />} />
        <Route path="/mesh/live" element={<Navigate to="/mesh" replace />} />
        <Route path="*" element={<Navigate to="/mesh" replace />} />
      </Routes>
    </div>
  );
}
