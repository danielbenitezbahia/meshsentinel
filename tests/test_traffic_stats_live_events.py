"""Tests para mesh_live_events (mapa en vivo /mesh/live, experimental):
record_live_event / prune_live_events. Ver traffic_stats.py y el plan de
/mesh/live para el contexto completo (captura pasiva desde interface.py,
sin deduplicar por packet_id, retención propia separada de
cleanup_old_data)."""
import importlib.util
import os
import sqlite3
import tempfile
import unittest

MODULE_PATH = os.path.join(os.path.dirname(__file__), "..", "traffic_stats.py")
spec = importlib.util.spec_from_file_location("traffic_stats", MODULE_PATH)
ts = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ts)


class RecordLiveEventTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        self._tmp.close()
        self._orig_path = ts.DB_PATH
        self._orig_enabled = ts.LIVE_CAPTURE_ENABLED
        ts.DB_PATH = self._tmp.name
        ts.init_db()

    def tearDown(self):
        ts.DB_PATH = self._orig_path
        ts.LIVE_CAPTURE_ENABLED = self._orig_enabled
        if os.path.exists(self._tmp.name):
            os.unlink(self._tmp.name)

    def _rows(self):
        con = sqlite3.connect(ts.DB_PATH)
        con.row_factory = sqlite3.Row
        rows = con.execute("SELECT * FROM mesh_live_events ORDER BY id").fetchall()
        con.close()
        return [dict(r) for r in rows]

    def test_guarda_todos_los_campos(self):
        ts.record_live_event(
            0, "!aaa1", "POSITION_APP", "MediumFast", 0, 6.5,
            rx_rssi=-98.0, hop_start=3, hop_limit=2, hops_consumed=1,
            to_id="^all", is_broadcast=1, relay_node_hint="4a",
            packet_id=998877, via_mqtt=0,
        )
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["node_id"], "!aaa1")
        self.assertEqual(r["portnum"], "POSITION_APP")
        self.assertEqual(r["channel_name"], "MediumFast")
        self.assertEqual(r["rx_snr"], 6.5)
        self.assertEqual(r["rx_rssi"], -98.0)
        self.assertEqual(r["hop_start"], 3)
        self.assertEqual(r["hop_limit"], 2)
        self.assertEqual(r["hops_consumed"], 1)
        self.assertEqual(r["to_id"], "^all")
        self.assertEqual(r["is_broadcast"], 1)
        self.assertEqual(r["relay_node_hint"], "4a")
        self.assertEqual(r["packet_id"], 998877)
        self.assertEqual(r["via_mqtt"], 0)
        self.assertIn("ts", r)

    def test_no_deduplica_por_packet_id(self):
        # A propósito: el mismo paquete puede llegarle al BBS más de una vez
        # por rutas distintas con ruteo por inundación -- cada recepción es
        # una observación real de propagación, no un duplicado a filtrar.
        for _ in range(3):
            ts.record_live_event(0, "!aaa1", "TEXT_MESSAGE_APP", "", 0, None, packet_id=42)
        self.assertEqual(len(self._rows()), 3)

    def test_respeta_el_flag_de_apagado(self):
        ts.LIVE_CAPTURE_ENABLED = False
        ts.record_live_event(0, "!aaa1", "TEXT_MESSAGE_APP", "", 0, None)
        self.assertEqual(len(self._rows()), 0)

    def test_campos_opcionales_pueden_faltar(self):
        ts.record_live_event(0, "!aaa1", "NODEINFO_APP", "", 0, None)
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]["rx_rssi"])
        self.assertIsNone(rows[0]["hop_start"])
        self.assertIsNone(rows[0]["relay_node_hint"])


class PruneLiveEventsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
        self._tmp.close()
        self._orig_path = ts.DB_PATH
        ts.DB_PATH = self._tmp.name
        ts.init_db()

    def tearDown(self):
        ts.DB_PATH = self._orig_path
        if os.path.exists(self._tmp.name):
            os.unlink(self._tmp.name)

    def _count(self):
        con = sqlite3.connect(ts.DB_PATH)
        n = con.execute("SELECT COUNT(*) FROM mesh_live_events").fetchone()[0]
        con.close()
        return n

    def _set_all_ts(self, ts_value):
        con = sqlite3.connect(ts.DB_PATH)
        con.execute("UPDATE mesh_live_events SET ts = ?", (ts_value,))
        con.commit()
        con.close()

    def test_borra_eventos_mas_viejos_que_days(self):
        ts.record_live_event(0, "!aaa1", "POSITION_APP", "", 0, None)
        self._set_all_ts(ts._now() - 8 * 86400)
        deleted = ts.prune_live_events(days=7)
        self.assertEqual(deleted, 1)
        self.assertEqual(self._count(), 0)

    def test_no_borra_eventos_recientes(self):
        ts.record_live_event(0, "!aaa1", "POSITION_APP", "", 0, None)
        deleted = ts.prune_live_events(days=7)
        self.assertEqual(deleted, 0)
        self.assertEqual(self._count(), 1)

    def test_tope_duro_max_rows_aunque_sean_recientes(self):
        for i in range(10):
            ts.record_live_event(0, f"!aaa{i}", "POSITION_APP", "", 0, None)
        deleted = ts.prune_live_events(days=7, max_rows=4)
        self.assertEqual(self._count(), 4)
        self.assertEqual(deleted, 6)

    def test_mantiene_las_filas_mas_nuevas_al_aplicar_el_tope(self):
        for i in range(5):
            ts.record_live_event(0, f"!node{i}", "POSITION_APP", "", 0, None)
        ts.prune_live_events(days=7, max_rows=2)
        con = sqlite3.connect(ts.DB_PATH)
        remaining = [r[0] for r in con.execute("SELECT node_id FROM mesh_live_events ORDER BY id").fetchall()]
        con.close()
        self.assertEqual(remaining, ["!node3", "!node4"])


if __name__ == "__main__":
    unittest.main()
