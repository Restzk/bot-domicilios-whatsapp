"""Pruebas del respaldo diario automático y de la alerta en /salud."""
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

from app import crear_app
from bot import db, tareas

Z = ZoneInfo("America/Bogota")
LUNES_3AM = datetime(2026, 11, 2, 3, 0, tzinfo=Z)
LUNES_5AM = datetime(2026, 11, 2, 5, 0, tzinfo=Z)
LUNES_9PM = datetime(2026, 11, 2, 21, 0, tzinfo=Z)
MARTES_5AM = datetime(2026, 11, 3, 5, 0, tzinfo=Z)


class TestRespaldoDiario(unittest.TestCase):
    def setUp(self):
        with db.db() as con:
            con.execute("DELETE FROM tareas")
        self.carpeta = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict("os.environ", {"RESPALDOS_DIR": self.carpeta.name, "RESPALDO_HORA": "4"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.carpeta.cleanup()

    def copias(self):
        return list(Path(self.carpeta.name).glob("pedidos-*.db"))

    def test_espera_a_la_hora_y_lo_hace_una_vez_al_dia(self):
        self.assertIsNone(tareas.una_vuelta(LUNES_3AM))   # antes de las 4 a. m.
        self.assertIsNotNone(tareas.una_vuelta(LUNES_5AM))
        self.assertIsNone(tareas.una_vuelta(LUNES_9PM))   # ya se hizo hoy
        self.assertIsNotNone(tareas.una_vuelta(MARTES_5AM))
        self.assertEqual(db.ultima_vez("respaldo"), "2026-11-03")

    def test_dos_procesos_no_lo_hacen_dos_veces(self):
        self.assertTrue(db.reclamar_tarea("respaldo", "2026-11-02"))
        self.assertFalse(db.reclamar_tarea("respaldo", "2026-11-02"))  # el segundo proceso no lo repite

    def test_si_falla_se_reintenta_en_la_siguiente_vuelta(self):
        with mock.patch("bot.respaldos.respaldar", side_effect=OSError("disco lleno")):
            self.assertIsNone(tareas.una_vuelta(LUNES_5AM))
        self.assertIsNone(db.ultima_vez("respaldo"))      # no quedó marcado como hecho
        self.assertIsNotNone(tareas.una_vuelta(LUNES_9PM))  # la siguiente vuelta sí lo hace

    def test_cada_vuelta_vence_los_links(self):
        with mock.patch("bot.pagos.expirar_pedidos_vencidos") as expirar:
            tareas.una_vuelta(LUNES_3AM)
        expirar.assert_called_once()

    def test_salud_avisa_si_el_respaldo_se_atrasa(self):
        c = crear_app().test_client()
        self.assertEqual(c.get("/salud").status_code, 200)     # recién publicado: aún no toca
        db.reclamar_tarea("respaldo", "2026-01-01")             # el último fue hace meses
        r = c.get("/salud")
        self.assertEqual(r.status_code, 503)
        self.assertIn("respaldo atrasado", r.get_data(as_text=True))
        db.reclamar_tarea("respaldo", datetime.now(Z).date().isoformat())
        self.assertEqual(c.get("/salud").status_code, 200)


if __name__ == "__main__":
    unittest.main()
