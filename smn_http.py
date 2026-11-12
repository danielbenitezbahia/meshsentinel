"""Fetch compartido para los feeds del SMN, con reintento por User-Agent.

SMN le aplica 429 sostenido (horas, no segundos) al User-Agent default de
urllib pese a un volumen de requests muy por debajo del limite que ellos
mismos publican -- ver bbs_system.py check_short_term_alerts(). Si en el
futuro vuelve a pasar lo mismo con un User-Agent de navegador fijo, esto
prueba los siguientes de la lista antes de rendirse.
"""

import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

USER_AGENTS = [
    "Mozilla/5.0 (X11; Linux armv7l) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15",
]


def fetch_xml(url: str, timeout: int = 30) -> bytes:
    """Descarga `url`. Si el servidor devuelve 429, reintenta con el
    siguiente User-Agent de USER_AGENTS (con una pausa corta entre
    intentos) antes de propagar el error."""
    last_exc = None
    for i, ua in enumerate(USER_AGENTS):
        req = Request(url, headers={"User-Agent": ua})
        try:
            with urlopen(req, timeout=timeout) as r:
                return r.read()
        except HTTPError as exc:
            last_exc = exc
            if exc.code != 429 or i == len(USER_AGENTS) - 1:
                raise
            time.sleep(2)
    raise last_exc
