menu_name = "Alertas Vigentes SMN"

SIN_ALERTAS = "No hay alertas vigentes para las próximas 72hs. en el Sudoeste Bonaerense."

# Fuente+aviso detrás de "f" nomás, no repetido en cada respuesta -- cada
# respuesta ya ocupa tiempo de aire real en la mesh, no vale la pena
# agregarle esto de nuevo cada vez que alguien refresca o repregunta.
FUENTE_SMN = (
    "ℹ️ FUENTE Y AVISO\n"
    "Datos del Servicio Meteorológico Nacional:\n"
    "https://ssl.smn.gob.ar\n"
    "Extraídos automáticamente del feed oficial -- pueden\n"
    "demorar en reflejar cambios o tener errores de\n"
    "interpretación. Verificá siempre en la fuente oficial.\n"
    "0. ↩ Volver"
)


def _render(bbs_system):
    messages = bbs_system.build_smn_messages_by_partido()
    body = "\n---\n".join(messages) if messages else SIN_ALERTAS
    return f"{body}\n\n0. ↩ Volver\nf. ℹ️ Fuente / aviso"


def display_menu(bbs_system):
    """Recibe bbs_system (ver BBSSystem._call_display_menu) para mostrar
    las alertas vigentes apenas se entra al menú, sin un paso intermedio."""
    return _render(bbs_system)


def process_command(user_id, command, bbs_system):
    cmd = command.strip().lower()
    if cmd == "0" or cmd == "cd ..":
        return "__back__"
    if cmd == "f":
        return FUENTE_SMN
    # Cualquier otra entrada vuelve a consultar en vivo (funciona como "refrescar").
    return _render(bbs_system)
