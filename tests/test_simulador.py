import contextlib
import io
import unittest

import simulador
from bot import config, db
from tests.test_pagos import pedir_con_link


def wompi(telefono, comando):
    with contextlib.redirect_stdout(io.StringIO()):
        return simulador.simular_wompi("don-mario", config.NEGOCIOS["don-mario"], telefono, comando)


class TestWompiDelSimulador(unittest.TestCase):
    def test_pagar_aprueba_y_repetir_no_hace_nada(self):
        _, _, pid = pedir_con_link("s-pagar")
        self.assertEqual(wompi("s-pagar", "$pagar")[1]["estado"], "APROBADO")
        self.assertEqual(wompi("s-pagar", "$pagar"), (200, None))
        self.assertEqual(db.estado_pedido(pid), "APROBADO")

    def test_impostor_rechazado_monto_raro_y_tarjeta_rechazada(self):
        _, _, pid = pedir_con_link("s-falso")
        self.assertEqual(wompi("s-falso", "$falso"), (401, None))
        self.assertEqual(db.estado_pedido(pid), "PENDIENTE")
        self.assertEqual(wompi("s-falso", "$monto 1000")[1]["estado"], "REVISAR")
        pedir_con_link("s-rechazo")
        self.assertEqual(wompi("s-rechazo", "$rechazar")[1]["estado"], "RECHAZADO")

    def test_sin_pedido_con_link(self):
        self.assertIsNone(wompi("s-nadie", "$pagar"))

    def test_modo_demo_solo_si_faltan_llaves(self):
        con_llaves = {"pagos": {"link": {"public_key": "a", "integrity_secret": "b", "events_secret": "c"}}}
        self.assertFalse(simulador.activar_wompi_demo(con_llaves))
        self.assertEqual(con_llaves["pagos"]["link"]["public_key"], "a")      # no pisa llaves reales
        sin_llaves = {"pagos": {"efectivo": True}}
        self.assertTrue(simulador.activar_wompi_demo(sin_llaves))
        self.assertEqual(sin_llaves["pagos"]["link"]["public_key"], "pub_test_DEMO")


if __name__ == "__main__":
    unittest.main()
