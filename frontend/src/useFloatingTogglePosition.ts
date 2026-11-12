import { useEffect, useState, type RefObject } from "react";

/** Posición (fixed, respecto al viewport) para flotar justo debajo de los
 * controles de zoom de MapLibre, pegado a la esquina superior derecha del
 * área del mapa -- medida en vivo porque esa esquina se mueve según si hay
 * cartel de error, altura de la topbar, etc. */
export function useFloatingTogglePosition(containerRef: RefObject<HTMLElement | null>) {
  const [pos, setPos] = useState({ top: 110, right: 16 });

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const update = () => {
      const rect = el.getBoundingClientRect();
      setPos({
        top: Math.round(rect.top + 110),
        right: Math.round(window.innerWidth - rect.right + 16),
      });
    };

    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    window.addEventListener("resize", update);
    return () => {
      ro.disconnect();
      window.removeEventListener("resize", update);
    };
  }, [containerRef]);

  return pos;
}

/** Igual que useFloatingTogglePosition (esquina superior DERECHA, mismo
 * cálculo de `right`), pero con el offset vertical a elección del caller en
 * vez de fijo en 110 -- lo usa el toggle Mapa clásico/En vivo de /mesh
 * (MeshRoute en App.tsx), que necesita una altura distinta según el modo:
 * en "classic" el toggle interno 2D/3D ya usa +110 medido desde más abajo
 * (después de la topbar propia de MeshView), así que ahí no hay choque;
 * en "live" la topbar de MeshLiveView es más baja pero sus propios
 * controles (selector de heatmap, En vivo/Replay) ya ocupan ese mismo
 * borde derecho, y apenas termina esa topbar empieza el panel "Log de
 * eventos" a todo lo alto -- no hay offset que garantice cero superposición
 * ahí, se elige el que mejor cae debajo de una topbar de una sola fila. */
export function useFloatingTopRight(containerRef: RefObject<HTMLElement | null>, topOffset: number) {
  const [pos, setPos] = useState({ top: topOffset, right: 16 });

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const update = () => {
      const rect = el.getBoundingClientRect();
      setPos({
        top: Math.round(rect.top + topOffset),
        right: Math.round(window.innerWidth - rect.right + 16),
      });
    };

    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    window.addEventListener("resize", update);
    return () => {
      ro.disconnect();
      window.removeEventListener("resize", update);
    };
  }, [containerRef, topOffset]);

  return pos;
}

/** Posición (fixed, respecto al viewport) pegada a la esquina superior
 * IZQUIERDA del área del mapa -- usada por el toggle de tema día/noche en
 * Mesh3DView, donde la esquina superior derecha ya está ocupada por el
 * NavigationControl de MapLibre y por btn-view-toggle. Mismo motivo que
 * btn-view-toggle para usar fixed+portal en vez de absolute (ver
 * App.css: .btn-view-toggle). */
export function useFloatingTopLeft(containerRef: RefObject<HTMLElement | null>) {
  const [pos, setPos] = useState({ top: 10, left: 10 });

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const update = () => {
      const rect = el.getBoundingClientRect();
      setPos({
        top: Math.round(rect.top + 10),
        left: Math.round(rect.left + 10),
      });
    };

    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    window.addEventListener("resize", update);
    return () => {
      ro.disconnect();
      window.removeEventListener("resize", update);
    };
  }, [containerRef]);

  return pos;
}
