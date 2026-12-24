"""Tests para edes_scraper.py: scraper de cortes programados de EDES.

Cubre: parseo contra el HTML real bajado a mano (fixture), casos
sinteticos (varias localidades el mismo dia, varios dias en la pagina,
pagina sin cortes), el bug ya encontrado y corregido de "Av." truncando
la lista de calles, inferencia de año sin romper en fin de año, y el
guardado/lectura en sqlite (que get_latest_outages() devuelva solo la
corrida mas reciente). No depende de red: parse() se prueba con HTML
fijo, fetch_html() no se llama en los tests.
"""
import importlib.util
import os
import tempfile
import unittest
from datetime import date

MODULE_PATH = os.path.join(os.path.dirname(__file__), "..", "edes_scraper.py")
FIXTURE_PATH = os.path.join(os.path.dirname(__file__), "fixtures", "edes_sample.html")

spec = importlib.util.spec_from_file_location("edes_scraper", MODULE_PATH)
edes_scraper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(edes_scraper)


class TestParseRealFixture(unittest.TestCase):
    """HTML real bajado de https://www.infoedes.com/obras-en-tu-barrio/
    el 2026-10-22 (ver tests/fixtures/edes_sample.html)."""

    def setUp(self):
        with open(FIXTURE_PATH, encoding="utf-8") as f:
            self.html = f.read()

    def test_encuentra_las_dos_franjas_horarias(self):
        rows = edes_scraper.parse(self.html, reference=date(2026, 10, 22))
        self.assertEqual(len(rows), 2)

    def test_fecha_y_localidad_correctas(self):
        rows = edes_scraper.parse(self.html, reference=date(2026, 10, 22))
        for r in rows:
            self.assertEqual(r["outage_date"], "2026-10-22")
            self.assertEqual(r["locality"], "BAHIA BLANCA")

    def test_horarios_correctos(self):
        rows = edes_scraper.parse(self.html, reference=date(2026, 10, 22))
        self.assertEqual((rows[0]["time_start"], rows[0]["time_end"]), ("09:00", "13:00"))
        self.assertEqual((rows[1]["time_start"], rows[1]["time_end"]), ("10:00", "14:00"))

    def test_calles_con_abreviatura_av_no_se_truncan(self):
        # Bug real encontrado: "Av. Colon" se cortaba en "Av" porque el
        # regex paraba en el primer punto, sin saber que "Av." es una
        # abreviatura y no el fin de la lista.
        rows = edes_scraper.parse(self.html, reference=date(2026, 10, 22))
        self.assertIn("Av. Colon", rows[0]["streets"])
        self.assertNotEqual(rows[0]["streets"], "Paunero, Fitz Roy, Brickman, Av")

    def test_todas_las_calles_de_la_segunda_franja(self):
        rows = edes_scraper.parse(self.html, reference=date(2026, 10, 22))
        self.assertIn("Misiones", rows[1]["streets"])
        self.assertIn("Berutti", rows[1]["streets"])


class TestParseFormatoNuevo(unittest.TestCase):
    """EDES cambió de formato sin aviso entre el 2026-10-30 y el 2026-11-02
    (encontrado al investigar por qué dejaron de verse cortes nuevos: el
    scraper corría bien, pero parse() devolvía 0 filas desde ese cambio).
    HTML real bajado el 2026-11-02 (ver LAPRIDA/GUAMINI más abajo), con
    tres diferencias respecto al formato viejo: <b> en vez de <strong>, el
    <br/> ahora va DENTRO de esa etiqueta, y la frase después del horario
    varía ("afecta a la zona de X") o directamente no está."""

    def test_b_en_vez_de_strong_con_br_adentro(self):
        html = """
        <p><b>Lunes 2 de noviembre</b></p>
        <ul>
        <li><b>LAPRIDA<br /></b>&#8211; de 8 a 11hs, afecta a la zona de Las Hermanas</li>
        <li><b>GUAMINI<br /></b>&#8211; de 9 a 14hs</li>
        </ul>
        """
        rows = edes_scraper.parse(html, reference=date(2026, 11, 2))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["locality"], "LAPRIDA")
        self.assertEqual(rows[0]["streets"], "Las Hermanas")
        self.assertEqual((rows[0]["time_start"], rows[0]["time_end"]), ("08:00", "11:00"))

    def test_sin_frase_de_calles_igual_guarda_la_fila(self):
        # GUAMINI del caso real: ningún texto después del horario. Antes
        # del fix esta fila se perdía entera (SEGMENT_RE exigía la frase
        # "afecta al cuadrante..."); ahora horario+localidad alcanza.
        html = """
        <p><b>Lunes 2 de noviembre</b></p>
        <ul><li><b>GUAMINI<br /></b>&#8211; de 9 a 14hs</li></ul>
        """
        rows = edes_scraper.parse(html, reference=date(2026, 11, 2))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["locality"], "GUAMINI")
        self.assertEqual(rows[0]["streets"], "")

    def test_afecta_a_la_zona_de_se_limpia_igual_que_cuadrante(self):
        html = """
        <p><b>Lunes 2 de noviembre</b></p>
        <ul><li><b>LAPRIDA</b>&#8211; de 8 a 11hs, afecta a la zona de Las Hermanas</li></ul>
        """
        rows = edes_scraper.parse(html, reference=date(2026, 11, 2))
        self.assertEqual(rows[0]["streets"], "Las Hermanas")
        self.assertNotIn("afecta", rows[0]["streets"].lower())

    def test_formato_viejo_strong_sigue_funcionando(self):
        # El fix no debe romper el formato anterior si EDES vuelve a él,
        # o lo mezcla con <b> en distintas localidades del mismo día.
        html = """
        <p><b>Jueves 22 de octubre</b></p>
        <ul><li><strong>BAHIA BLANCA</strong><br>– de 9 a 13hs, afecta al cuadrante comprendido por las calles: Mitre.</li></ul>
        """
        rows = edes_scraper.parse(html, reference=date(2026, 10, 22))
        self.assertEqual(rows[0]["locality"], "BAHIA BLANCA")
        self.assertEqual(rows[0]["streets"], "Mitre.")

    def test_mezcla_strong_y_b_el_mismo_dia(self):
        html = """
        <p><b>Lunes 2 de noviembre</b></p>
        <ul>
        <li><strong>BAHIA BLANCA</strong><br>– de 9 a 13hs, afecta al cuadrante comprendido por las calles: Mitre.</li>
        <li><b>LAPRIDA<br /></b>– de 8 a 11hs, afecta a la zona de Las Hermanas</li>
        </ul>
        """
        rows = edes_scraper.parse(html, reference=date(2026, 11, 2))
        self.assertEqual(len(rows), 2)
        self.assertEqual({r["locality"] for r in rows}, {"BAHIA BLANCA", "LAPRIDA"})


class TestParseHorarioConMinutos(unittest.TestCase):
    """EDES dejó de dar resultados otra vez entre el 2026-11-05 y el
    2026-11-06 (0 filas, con day_blocks_found > 0 -- el mismo patrón de
    la vez anterior). Esta vez el cambio fue el horario: antes siempre
    hora en punto ("de 9 a 13hs"), ahora puede traer minutos en el inicio,
    el final, o los dos ("de 8:30 a 13hs", "de 8:30 a 13:30hs"). HTML real
    bajado el 2026-11-06. De paso, dos frases nuevas después del horario
    ("afecta a la calle X", "afecta a la localidad de X") que
    AFECTA_PREFIX_RE tampoco reconocía todavía."""

    def test_horario_real_bahia_blanca_con_minutos(self):
        html = """
        <p><b>Viernes 6 de noviembre</b></p>
        <ul>
        <li><b>BAHIA BLANCA</b><br />&#8211; de 8:30 a 13hs, afecta a la calle Espeche 102-198<br />&#8211; de 8:30 a 13:30hs, afecta a la localidad de Cerri.</li>
        </ul>
        """
        rows = edes_scraper.parse(html, reference=date(2026, 11, 6))
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0]["time_start"], rows[0]["time_end"]), ("08:30", "13:00"))
        self.assertEqual(rows[0]["streets"], "Espeche 102-198")
        self.assertEqual((rows[1]["time_start"], rows[1]["time_end"]), ("08:30", "13:30"))
        self.assertEqual(rows[1]["streets"], "Cerri.")
        self.assertNotIn("afecta", rows[0]["streets"].lower())
        self.assertNotIn("afecta", rows[1]["streets"].lower())

    def test_hora_en_punto_sigue_funcionando_sin_minutos(self):
        html = """
        <p><b>Lunes 2 de noviembre</b></p>
        <ul><li><b>LAPRIDA</b>&#8211; de 8 a 11hs, afecta a la zona de Las Hermanas</li></ul>
        """
        rows = edes_scraper.parse(html, reference=date(2026, 11, 2))
        self.assertEqual((rows[0]["time_start"], rows[0]["time_end"]), ("08:00", "11:00"))


class TestParseEncabezadoStrongYLocalidadPartida(unittest.TestCase):
    """EDES dejó de dar resultados otra vez entre el 2026-12-11 y el
    2026-12-19 (0 filas, day_blocks_found en 0 esta vez -- antes el
    encabezado del día era siempre <b>...</b>, ahora puede ser
    <strong>...</strong>). De paso, dos cosas más en el mismo HTML real:
    la localidad vino partida en dos tags consecutivos
    (<strong>BAHIA</strong> <strong>BLANCA</strong> en vez de un solo
    tag), y el PRIMER horario del día vino sin el "de" inicial ("– 8 a
    12:30hs" en vez de "– de 8 a 12:30hs"). HTML real bajado el
    2026-12-19."""

    def test_encabezado_strong_localidad_partida_y_horario_sin_de(self):
        html = """
        <p><strong>Sábado 19 de diciembre</strong></p>
        <ul>
        <li><strong>BAHIA</strong> <strong>BLANCA</strong><br />&#8211; 8 a 12:30hs, afecta al cuadrante comprendido por las calles: José Luis Ramirez Urtasun, Indiada, Pilmaiquen, Guardia Vieja<br />&#8211; de 8 a 12:30hs, afecta al cuadrante comprendido por las calles: Terrada, Nicolas Pirez, Vieytes, 17 de Mayo.</li>
        </ul>
        """
        rows = edes_scraper.parse(html, reference=date(2026, 12, 19))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["locality"], "BAHIA BLANCA")
        self.assertEqual(rows[1]["locality"], "BAHIA BLANCA")
        self.assertEqual((rows[0]["time_start"], rows[0]["time_end"]), ("08:00", "12:30"))
        self.assertEqual((rows[1]["time_start"], rows[1]["time_end"]), ("08:00", "12:30"))
        self.assertEqual(rows[0]["streets"], "José Luis Ramirez Urtasun, Indiada, Pilmaiquen, Guardia Vieja")

    def test_encabezado_b_sigue_funcionando(self):
        html = """
        <p><b>Lunes 2 de noviembre</b></p>
        <ul><li><b>LAPRIDA</b>&#8211; de 8 a 11hs, afecta a la zona de Las Hermanas</li></ul>
        """
        rows = edes_scraper.parse(html, reference=date(2026, 11, 2))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["locality"], "LAPRIDA")

    def test_localidad_en_un_solo_tag_sigue_funcionando(self):
        html = """
        <p><strong>Martes 20 de diciembre</strong></p>
        <ul><li><strong>CORONEL DORREGO</strong><br />&#8211; de 9 a 13hs, afecta a la zona de Centro</li></ul>
        """
        rows = edes_scraper.parse(html, reference=date(2026, 12, 20))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["locality"], "CORONEL DORREGO")


class TestParseSintetico(unittest.TestCase):
    def test_sin_cortes_programados_devuelve_lista_vacia(self):
        html = "<html><body><p>No hay obras programadas por el momento.</p></body></html>"
        self.assertEqual(edes_scraper.parse(html, reference=date(2026, 10, 22)), [])

    def test_html_vacio_devuelve_lista_vacia(self):
        self.assertEqual(edes_scraper.parse("", reference=date(2026, 10, 22)), [])

    def test_varias_localidades_el_mismo_dia(self):
        html = """
        <p><b>Viernes 23 de octubre</b></p>
        <ul>
          <li><strong>BAHIA BLANCA</strong><br>– de 8 a 12hs, afecta al cuadrante comprendido por las calles: Mitre, Rivadavia.</li>
          <li><strong>PUNTA ALTA</strong><br>– de 14 a 18hs, afecta al cuadrante comprendido por las calles: San Martin.</li>
        </ul>
        """
        rows = edes_scraper.parse(html, reference=date(2026, 10, 22))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["locality"], "BAHIA BLANCA")
        self.assertEqual(rows[1]["locality"], "PUNTA ALTA")

    def test_varios_dias_en_la_misma_pagina(self):
        html = """
        <p><b>Jueves 22 de octubre</b></p>
        <ul><li><strong>BAHIA BLANCA</strong><br>– de 9 a 13hs, afecta al cuadrante comprendido por las calles: Mitre.</li></ul>
        <p><b>Viernes 23 de octubre</b></p>
        <ul><li><strong>TORNQUIST</strong><br>– de 10 a 15hs, afecta al cuadrante comprendido por las calles: Belgrano.</li></ul>
        """
        rows = edes_scraper.parse(html, reference=date(2026, 10, 22))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["outage_date"], "2026-10-22")
        self.assertEqual(rows[1]["outage_date"], "2026-10-23")
        self.assertEqual(rows[1]["locality"], "TORNQUIST")

    def test_li_sin_strong_se_ignora_sin_romper(self):
        html = """
        <p><b>Jueves 22 de octubre</b></p>
        <ul><li>algo sin formato esperado</li></ul>
        """
        self.assertEqual(edes_scraper.parse(html, reference=date(2026, 10, 22)), [])

    def test_entidades_html_se_decodifican(self):
        html = """
        <p><b>Jueves 22 de octubre</b></p>
        <ul><li><strong>BAH&Iacute;A BLANCA</strong><br>&#8211; de 9 a 13hs, afecta al cuadrante comprendido por las calles: Alem &amp; Rivadavia.</li></ul>
        """
        rows = edes_scraper.parse(html, reference=date(2026, 10, 22))
        self.assertEqual(rows[0]["locality"], "BAHÍA BLANCA")
        self.assertIn("&", rows[0]["streets"])


class TestResolveYear(unittest.TestCase):
    def test_mismo_año_en_caso_normal(self):
        year = edes_scraper._resolve_year(25, 10, date(2026, 10, 22))
        self.assertEqual(year, 2026)

    def test_fin_de_año_la_pagina_menciona_enero_del_siguiente(self):
        # Estamos en diciembre 2026 y la pagina ya anuncia un corte para
        # "lunes 5 de enero" -- debe inferir 2027, no 2026.
        year = edes_scraper._resolve_year(5, 1, date(2026, 12, 28))
        self.assertEqual(year, 2027)


class TestStorageRoundtrip(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        self._tmp.close()
        self._orig_path = edes_scraper.DB_PATH
        edes_scraper.DB_PATH = self._tmp.name
        edes_scraper.init_db()

    def tearDown(self):
        edes_scraper.DB_PATH = self._orig_path
        if os.path.exists(self._tmp.name):
            os.unlink(self._tmp.name)

    def test_get_latest_outages_sin_datos(self):
        self.assertEqual(edes_scraper.get_latest_outages(), [])

    def test_store_y_get_latest_roundtrip(self):
        rows = [{
            "outage_date": "2026-10-22", "locality": "BAHIA BLANCA",
            "time_start": "09:00", "time_end": "13:00",
            "streets": "Mitre, Rivadavia", "raw_line": "raw",
        }]
        edes_scraper.store_scrape(rows, scraped_at=1000)
        latest = edes_scraper.get_latest_outages()
        self.assertEqual(len(latest), 1)
        self.assertEqual(latest[0]["locality"], "BAHIA BLANCA")

    def test_get_latest_solo_devuelve_la_corrida_mas_reciente(self):
        viejo = [{
            "outage_date": "2026-10-20", "locality": "VIEJO",
            "time_start": "09:00", "time_end": "10:00",
            "streets": "x", "raw_line": "raw",
        }]
        nuevo = [{
            "outage_date": "2026-10-22", "locality": "NUEVO",
            "time_start": "09:00", "time_end": "10:00",
            "streets": "y", "raw_line": "raw",
        }]
        edes_scraper.store_scrape(viejo, scraped_at=1000)
        edes_scraper.store_scrape(nuevo, scraped_at=2000)
        latest = edes_scraper.get_latest_outages()
        self.assertEqual(len(latest), 1)
        self.assertEqual(latest[0]["locality"], "NUEVO")

    def test_store_scrape_vacio_no_rompe(self):
        edes_scraper.store_scrape([], scraped_at=1000)
        self.assertEqual(edes_scraper.get_latest_outages(), [])

    def test_confirmacion_de_vacio_tapa_cortes_viejos_ya_vencidos(self):
        # EDES confirmó que ya no hay nada programado (ver NO_OUTAGES_RE),
        # pero la corrida vieja con cortes reales sigue en la tabla
        # outages (store_scrape no borra nada) -- no hay que seguir
        # mostrando esos cortes como si fueran los vigentes, la propia
        # página dice que ya no lo son. Encontrado 2026-12-24.
        viejo = [{
            "outage_date": "2026-12-19", "locality": "BAHIA BLANCA",
            "time_start": "08:00", "time_end": "12:30",
            "streets": "x", "raw_line": "raw",
        }]
        edes_scraper.store_scrape(viejo, scraped_at=1000)
        edes_scraper._log_scrape_attempt(ok=True, day_blocks_found=0, rows_found=0, error=None,
                                           confirmed_empty=True)
        self.assertEqual(edes_scraper.get_latest_outages(), [])

    def test_sin_confirmacion_de_vacio_sigue_mostrando_los_viejos(self):
        # Si la corrida más reciente NO confirmó explícitamente que no hay
        # nada (p.ej. el scraper todavía no corrió de nuevo, o dio un
        # error de red), hay que seguir mostrando los últimos cortes
        # reales conocidos en vez de vaciar todo a lo loco.
        viejo = [{
            "outage_date": "2026-12-19", "locality": "BAHIA BLANCA",
            "time_start": "08:00", "time_end": "12:30",
            "streets": "x", "raw_line": "raw",
        }]
        edes_scraper.store_scrape(viejo, scraped_at=1000)
        edes_scraper._log_scrape_attempt(ok=False, day_blocks_found=0, rows_found=0,
                                           error="network down", confirmed_empty=False)
        latest = edes_scraper.get_latest_outages()
        self.assertEqual(len(latest), 1)
        self.assertEqual(latest[0]["locality"], "BAHIA BLANCA")


class TestScraperHealth(unittest.TestCase):
    """get_scraper_health(): la señal para distinguir 'no hay nada
    programado' (day_blocks_found=0) de 'probablemente se rompió el
    parseo' (day_blocks_found>0 pero rows_found=0, varias veces seguidas)."""

    def setUp(self):
        self._tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        self._tmp.close()
        self._orig_path = edes_scraper.DB_PATH
        edes_scraper.DB_PATH = self._tmp.name
        edes_scraper.init_db()

    def tearDown(self):
        edes_scraper.DB_PATH = self._orig_path
        if os.path.exists(self._tmp.name):
            os.unlink(self._tmp.name)

    def test_sin_corridas_todavia(self):
        health = edes_scraper.get_scraper_health()
        self.assertIsNone(health["last_run_ts"])
        self.assertFalse(health["looks_broken"])

    def test_corridas_normales_sin_cortes_no_se_marcan_rotas(self):
        # Día real sin nada programado: la página ni pone el encabezado de
        # día, pero SÍ confirma explícitamente que no hay nada (ver
        # NO_OUTAGES_RE) -- eso es lo que la distingue de un formato roto.
        for _ in range(5):
            edes_scraper._log_scrape_attempt(ok=True, day_blocks_found=0, rows_found=0, error=None,
                                               confirmed_empty=True)
        health = edes_scraper.get_scraper_health()
        self.assertFalse(health["looks_broken"])

    def test_sin_encabezados_ni_confirmacion_se_marca_rota(self):
        # El caso nuevo (2026-12-19): ni un encabezado de día coincide (la
        # página cambió el tag del <p><b>/<strong>) NI aparece la frase de
        # "no hay nada programado" -- no puede ser un día real sin cortes,
        # tiene que ser un cambio de formato que no reconocemos.
        for _ in range(5):
            edes_scraper._log_scrape_attempt(ok=True, day_blocks_found=0, rows_found=0, error=None,
                                               confirmed_empty=False)
        health = edes_scraper.get_scraper_health()
        self.assertTrue(health["looks_broken"])

    def test_corridas_con_cortes_no_se_marcan_rotas(self):
        for _ in range(5):
            edes_scraper._log_scrape_attempt(ok=True, day_blocks_found=1, rows_found=2, error=None)
        health = edes_scraper.get_scraper_health()
        self.assertFalse(health["looks_broken"])
        self.assertEqual(health["last_rows_found"], 2)

    def test_encabezados_sin_filas_varias_veces_se_marca_rota(self):
        # El caso real: la página sigue publicando el día, pero el <li>
        # interno cambió y no se extrae nada de adentro.
        for _ in range(3):
            edes_scraper._log_scrape_attempt(ok=True, day_blocks_found=1, rows_found=0, error=None)
        health = edes_scraper.get_scraper_health()
        self.assertTrue(health["looks_broken"])

    def test_una_sola_corrida_vacia_no_alcanza_para_marcar_rota(self):
        # Evita falsos positivos por un glitch de red puntual.
        edes_scraper._log_scrape_attempt(ok=True, day_blocks_found=1, rows_found=0, error=None)
        health = edes_scraper.get_scraper_health()
        self.assertFalse(health["looks_broken"])

    def test_una_corrida_reciente_con_filas_saca_la_marca_de_rota(self):
        for _ in range(4):
            edes_scraper._log_scrape_attempt(ok=True, day_blocks_found=1, rows_found=0, error=None)
        edes_scraper._log_scrape_attempt(ok=True, day_blocks_found=1, rows_found=3, error=None)
        health = edes_scraper.get_scraper_health()
        self.assertFalse(health["looks_broken"])

    def test_run_registra_fetch_fallido_y_relanza(self):
        orig_fetch = edes_scraper.fetch_html
        edes_scraper.fetch_html = lambda: (_ for _ in ()).throw(RuntimeError("network down"))
        try:
            with self.assertRaises(RuntimeError):
                edes_scraper.run()
        finally:
            edes_scraper.fetch_html = orig_fetch
        health = edes_scraper.get_scraper_health()
        self.assertFalse(health["last_run_ok"])
        self.assertIn("network down", health["last_error"])

    def test_run_exitoso_registra_day_blocks_y_rows(self):
        html = """
        <p><b>Lunes 2 de noviembre</b></p>
        <ul><li><b>GUAMINI<br /></b>&#8211; de 9 a 14hs</li></ul>
        """
        orig_fetch = edes_scraper.fetch_html
        edes_scraper.fetch_html = lambda: html
        try:
            count = edes_scraper.run()
        finally:
            edes_scraper.fetch_html = orig_fetch
        self.assertEqual(count, 1)
        health = edes_scraper.get_scraper_health()
        self.assertTrue(health["last_run_ok"])
        self.assertEqual(health["last_day_blocks_found"], 1)
        self.assertEqual(health["last_rows_found"], 1)
        self.assertFalse(health["looks_broken"])

    def test_run_detecta_la_frase_de_confirmacion_real(self):
        # Texto real bajado el 2026-12-24 (recortado): la página confirma
        # que no hay nada programado en vez de poner encabezados de día.
        # Corre 3 veces seguidas (el mínimo para que looks_broken pueda
        # prenderse) para probar de verdad que NO_OUTAGES_RE lo reconoce --
        # con una sola corrida, looks_broken da False de cualquier forma.
        html = """
        <p>No se registran futuras interrupciones programadas.</p>
        <p>Los trabajos pueden implicar la interrupción del servicio...</p>
        """
        orig_fetch = edes_scraper.fetch_html
        edes_scraper.fetch_html = lambda: html
        try:
            for _ in range(3):
                count = edes_scraper.run()
        finally:
            edes_scraper.fetch_html = orig_fetch
        self.assertEqual(count, 0)
        health = edes_scraper.get_scraper_health()
        self.assertEqual(health["last_day_blocks_found"], 0)
        self.assertEqual(health["last_rows_found"], 0)
        self.assertFalse(health["looks_broken"])


if __name__ == "__main__":
    unittest.main()
