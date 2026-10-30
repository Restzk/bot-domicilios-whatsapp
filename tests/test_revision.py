"""Pruebas de los errores que encontró la revisión de código (cada una fallaba antes del arreglo)."""
import copy
import unittest
from unittest import mock

from bot import config, db, dueno, flujo, pagos
from bot.calculos import leer_valor
from tests.test_flujo import VIERNES_7PM, conversar, ultimo_pedido
from tests.test_pagos import evento, pedir_con_link

NEGOCIO = config.NEGOCIOS["don-mario"]
TRANSFERENCIA = ["hola", "3", "2", "0", "ana", "1", "Calle 10 #5-20", "2", "si"]
EFECTIVO_HASTA_CONFIRMAR = ["hola", "1", "1", "0", "ana", "1", "Calle 10 #5-20", "1", "exacto"]


def comando(texto):
    return dueno.manejar("don-mario", NEGOCIO, texto)


class TestAvisosDePago(unittest.TestCase):
    def test_el_aviso_a_cocina_sale_con_el_pago_ya_guardado(self):
        _, ref, pid = pedir_con_link("r-orden")
        estados_vistos = []
        with mock.patch("bot.notificaciones.pedido_pagado",
                        side_effect=lambda *a, **k: estados_vistos.append(db.estado_pedido(pid))):
            pagos.procesar_evento_pago("don-mario", evento(ref, "APPROVED", 5900000, tx_id="o-1"))
        self.assertEqual(estados_vistos, ["APROBADO"])  # otra conexión ya lo ve: la transacción estaba cerrada

    def test_si_el_aviso_falla_el_pago_no_se_pierde_y_wompi_recibe_200(self):
        _, ref, pid = pedir_con_link("r-falla-aviso")
        with mock.patch("bot.notificaciones.pedido_pagado", side_effect=RuntimeError("Meta caído")):
            codigo, resultado = pagos.procesar_evento_pago("don-mario", evento(ref, "APPROVED", 5900000, tx_id="o-2"))
        self.assertEqual((codigo, resultado["estado"]), (200, "APROBADO"))  # el cliente igual recibe su aviso
        self.assertEqual(db.estado_pedido(pid), "APROBADO")

    def test_monto_raro_repetido_alerta_una_sola_vez(self):
        _, ref, _ = pedir_con_link("r-revisar")
        with mock.patch("bot.notificaciones.alerta_monto") as alerta:
            r1 = pagos.procesar_evento_pago("don-mario", evento(ref, "APPROVED", 100, tx_id="o-3"))
            r2 = pagos.procesar_evento_pago("don-mario", evento(ref, "APPROVED", 100, tx_id="o-3"))
        self.assertEqual((r1[1]["estado"], r2), ("REVISAR", (200, None)))
        alerta.assert_called_once()


class TestPedidosDobles(unittest.TestCase):
    def test_dos_si_al_mismo_tiempo_crean_un_solo_pedido(self):
        tel = "r-doble"
        conversar(tel, EFECTIVO_HASTA_CONFIRMAR)
        s = db.cargar_sesion("don-mario", tel)
        # Dos workers leyeron la misma sesión antes de que cualquiera guardara: ambos procesan "si"
        with mock.patch("bot.notificaciones.nuevo_pedido") as aviso:
            r1, s1 = flujo._procesar("don-mario", NEGOCIO, tel, "si", VIERNES_7PM, copy.deepcopy(s))
            r2, s2 = flujo._procesar("don-mario", NEGOCIO, tel, "si", VIERNES_7PM, copy.deepcopy(s))
        self.assertEqual(s1["pedido_id"], s2["pedido_id"])
        aviso.assert_called_once()                       # la cocina recibe un solo aviso
        with db.db() as con:
            n = con.execute("SELECT COUNT(*) FROM pedidos WHERE telefono=?", (tel,)).fetchone()[0]
        self.assertEqual(n, 1)


class TestPedidosCancelados(unittest.TestCase):
    def test_cancelado_no_acepta_comprobante_ni_pagado(self):
        tel = "r-cancelado"
        conversar(tel, TRANSFERENCIA)
        pid = ultimo_pedido(tel)["id"]
        comando(f"cancelar {pid}")
        self.assertIn("No tenemos un pago pendiente", flujo.recibir_comprobante("don-mario", tel, "m-1"))
        respuesta, avisos = comando(f"pagado {pid}")
        self.assertIn("está cancelado", respuesta)
        self.assertEqual(avisos, [])
        self.assertEqual(db.estado_pedido(pid), "PENDIENTE")


class TestMensajesDespuesDelPedido(unittest.TestCase):
    def test_transferencia_confirmada_ya_no_pide_comprobante(self):
        tel = "r-fin-transf"
        conversar(tel, TRANSFERENCIA)
        comando(f"pagado {ultimo_pedido(tel)['id']}")
        r = conversar(tel, ["ya viene?"])
        self.assertIn("en preparación", r)
        self.assertNotIn("comprobante", r)

    def test_pagado_por_link_y_cancelado_no_dice_en_camino(self):
        _, ref, pid = pedir_con_link("r-fin-link")
        pagos.procesar_evento_pago("don-mario", evento(ref, "APPROVED", 5900000, tx_id="o-4"))
        self.assertIn("en preparación", flujo.handle_message("don-mario", "r-fin-link", "?", VIERNES_7PM))
        comando(f"cancelar {pid}")
        r = flujo.handle_message("don-mario", "r-fin-link", "?", VIERNES_7PM)
        self.assertIn("fue cancelado", r)
        self.assertNotIn("en camino", r)

    def test_despues_de_salio_dice_en_camino(self):
        tel = "r-fin-salio"
        conversar(tel, EFECTIVO_HASTA_CONFIRMAR + ["si"])
        comando(f"salio {ultimo_pedido(tel)['id']}")
        self.assertIn("va en camino", conversar(tel, ["?"]))


class TestValorEnEfectivo(unittest.TestCase):
    def test_solo_se_lee_el_primer_numero(self):
        self.assertEqual(leer_valor("50 o 100 mil"), 50000)
        self.assertEqual(leer_valor("$100.000,50"), 100000)
        self.assertEqual(leer_valor("pago con 1.500.000"), 1500000)
        self.assertEqual(leer_valor("100 mil"), 100000)

    def test_valor_absurdo_se_vuelve_a_preguntar(self):
        tel = "r-efectivo"
        r = conversar(tel, EFECTIVO_HASTA_CONFIRMAR[:-1] + ["5.000.000"])
        self.assertIn("parece demasiado", r)
        self.assertIn("Resumen", conversar(tel, ["50000"]))


class TestExpiracion(unittest.TestCase):
    def test_no_se_revisa_en_cada_mensaje(self):
        pagos.expirar_pedidos_vencidos()
        with mock.patch("bot.db.expirar_links") as expirar:
            pagos.expirar_si_toca()
        expirar.assert_not_called()  # acaba de revisar: espera CADA_CUANTO_EXPIRAR segundos


if __name__ == "__main__":
    unittest.main()
