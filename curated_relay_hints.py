"""Rutas conocidas por el operador a partir de conocimiento real del terreno
(cerros, línea de vista, qué repetidor de infraestructura sirve a qué zona),
no de evidencia automática del protocolo -- para nodos sin relay_node_hint
resuelto, sin traceroute vigente y sin un vecino único en node_neighbors (lo
que hoy cae en evidence_tier "unknown", sin línea en el mapa en vivo).

Se usa como ÚLTIMO recurso en api.py (_format_live_event), por debajo
incluso de "inferred" -- es explícitamente especulativo, nunca se extiende
hasta el BBS (ver tierLineStyle("speculated") en MeshLiveMap.tsx): solo
afirma "este nodo generalmente entra a la mesh por acá", no "este es el
camino completo hasta el BBS" (puede haber más saltos desconocidos después).

Mantener actualizado a mano a medida que se identifican más casos reales.
Clave: node_id del origen. Valor: node_id del relay de infraestructura por
el que entra a la mesh. Siempre con el nombre de los dos en el comentario,
el id solo no dice nada al releer esto en unos meses.
"""

CURATED_RELAY_HINTS = {
    "!1a23caeb": "!7330ab2b",  # ElArroyoMesh -> Cura Malal (Nodo infra)
    # Villa Ventana (pueblo): solo tiene acceso a la mesh vía los nodos de
    # infra Tres Picos o Cerro Carpa (confirmado por el operador). De los
    # dos, Cerro Carpa (!fcb6f79f) es el de mejor SNR reportado en
    # node_neighbors para estos dos nodos -- Villa Gorrión: -2.5 (Cerro
    # Carpa) vs -8.75 (Tres Picos); Villa Churrinche: -13.5 vs -14.25.
    "!33688278": "!fcb6f79f",  # Villa Gorrión Móvil -> Cerro Carpa
    "!b215cff4": "!fcb6f79f",  # Villa Churrinche (Dani) -> Cerro Carpa
}
