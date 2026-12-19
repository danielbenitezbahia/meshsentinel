"""Fetch compartido para los feeds del SMN, con reintento adaptativo.

Los dos feeds que usa este proyecto reaccionan AL REVES uno del otro frente
al User-Agent:

- avisocorto_GeoRSS.xml (corto plazo) devuelve 429 sostenido (horas) al UA
  default de urllib, pero funciona con un UA de navegador.
- CAP/AR.php (largo plazo) funciona con el UA default de urllib, pero un UA
  de navegador le hace servir la pagina de challenge de Cloudflare (HTML,
  no XML) -- confirmado el 2026-11-13, rompia el scraper de alertas por
  partido en silencio (ParseError atrapado por el try/except de
  refresh_weather_alerts).

Por eso probamos primero el UA default (lo que necesita CAP/AR.php) y solo
si eso falla (429, o la respuesta no es XML -- p.ej. un challenge page)
probamos los de navegador como respaldo. Si en el futuro alguno de los dos
feeds cambia de comportamiento, este orden sigue cubriendo ambos casos sin
tocar los scrapers.
"""

import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

USER_AGENTS = [
    "Mozilla/5.0 (X11; Linux armv7l) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15",
]


def _looks_like_xml(data: bytes) -> bool:
    head = data.lstrip()[:100].lower()
    return head.startswith(b"<?xml") or head.startswith(b"<rss") or head.startswith(b"<feed")


def fetch_xml(url: str, timeout: int = 30) -> bytes:
    """Descarga `url`. Prueba primero sin User-Agent custom (default de
    urllib). Si eso da 429 o devuelve algo que no es XML, prueba cada UA
    de USER_AGENTS en orden antes de rendirse."""
    last_exc = None
    for ua in [None] + USER_AGENTS:
        headers = {"User-Agent": ua} if ua else {}
        req = Request(url, headers=headers)
        try:
            with urlopen(req, timeout=timeout) as r:
                data = r.read()
        except HTTPError as exc:
            last_exc = exc
            if exc.code == 429:
                time.sleep(2)
                continue
            raise

        if _looks_like_xml(data):
            return data
        last_exc = ValueError(f"Respuesta de {url} no parece XML (UA={ua!r}): {data[:80]!r}")

    raise last_exc
