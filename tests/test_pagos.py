import hashlib
import unittest
from datetime import datetime
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo

from bot import db, flujo, pagos, textos

EVENTOS = "test_events_secret"
INTEGRIDAD = "test_integrity_secret"
VIERNES_7PM = datetime(2026, 10, 23, 19, 0, tzinfo=ZoneInfo("America/Bogota"))


def pedir_con_link(telefono):
    """Pedido completo pagando con link. Devuelve (link, referencia, pedido_id)."""
    for msg in ["hola", "1", "2", "0", "ana", "1", "Calle 10 #5-20", "3"]:
        flujo.handle_message("don-mario", telefono, msg, VIERNES_7PM)
    respuesta = flujo.handle_message("don-mario", telefono, "si", VIERNES_7PM)
    link = next(p for p in respuesta.split() if p.startswith("https://"))
    s = db.cargar_sesion("don-mario", telefono)
    return link, parse_qs(urlparse(link).query)["reference"][0], s["pedido_id"]  # total: 59.000


def evento(referencia, estado, monto, secreto=EVENTOS, tx_id="1234-5678-90", ts=1760000000):
    """Aviso de Wompi firmado igual que lo firma Wompi."""
    cadena = tx_id + estado + str(monto) + str(ts) + secreto
    return {
        "event": "transaction.updated",
        "data": {"transaction": {"id": tx_id, "reference": referencia, "status": estado,
                                 "amount_in_cents": monto, "currency": "COP"}},
        "timestamp": ts,
        "sent_at": "2026-10-23T19:05:00.000Z",
        "signature": {"properties": ["transaction.id", "transaction.status", "transaction.amount_in_cents"],
                      "checksum": hashlib.sha256(cadena.encode()).hexdigest()},
    }


class TestLinkDePago(unittest.TestCase):
    def test_link_con_valor_exacto_referencia_y_firma_de_integridad(self):
        link, ref, pid = pedir_con_link("p-link")
        params = parse_qs(urlparse(link).query)
        expira = params["expiration-time"][0]
        esperado = hashlib.sha256(f"{ref}5900000COP{expira}{INTEGRIDAD}".encode()).hexdigest()
        self.assertTrue(link.startswith("https://checkout.wompi.co/p/"))
        self.assertRegex(expira, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.000Z$")
        self.assertEqual(params["amount-in-cents"], ["5900000"])
        self.assertEqual(params["signature:integrity"], [esperado])
        self.assertEqual(db.estado_pedido(pid), "PENDIENTE")


class TestWebhookDePagos(unittest.TestCase):
    def test_firma_falsa_se_rechaza(self):
        _, ref, pid = pedir_con_link("p-firma")
        codigo, res = pagos.procesar_evento_pago("don-mario", evento(ref, "APPROVED", 5900000, secreto="otro"))
        self.assertEqual((codigo, res), (401, None))
        self.assertEqual(db.estado_pedido(pid), "PENDIENTE")

    def test_aprobado_y_repetido_no_duplica(self):
        _, ref, pid = pedir_con_link("p-aprobado")
        codigo, res = pagos.procesar_evento_pago("don-mario", evento(ref, "APPROVED", 5900000))
        self.assertEqual((codigo, res["estado"], res["tardio"]), (200, "APROBADO", False))
        self.assertEqual(db.estado_pedido(pid), "APROBADO")
        codigo, res = pagos.procesar_evento_pago("don-mario", evento(ref, "APPROVED", 5900000))
        self.assertEqual((codigo, res), (200, None))  # el segundo aviso no hace nada
        self.assertIn("confirmado", flujo.handle_message("don-mario", "p-aprobado", "ya pague", VIERNES_7PM))

    def test_monto_distinto_queda_para_revision(self):
        _, ref, pid = pedir_con_link("p-monto")
        _, res = pagos.procesar_evento_pago("don-mario", evento(ref, "APPROVED", 100000, tx_id="9999"))
        self.assertEqual(res["estado"], "REVISAR")
        self.assertEqual(db.estado_pedido(pid), "REVISAR")

    def test_aviso_con_monto_raro_no_deshace_un_pago_aprobado(self):
        _, ref, pid = pedir_con_link("p-no-baja")
        pagos.procesar_evento_pago("don-mario", evento(ref, "APPROVED", 5900000, tx_id="3333"))
        _, res = pagos.procesar_evento_pago("don-mario", evento(ref, "APPROVED", 100, tx_id="4444"))
        self.assertIsNone(res)
        self.assertEqual(db.estado_pedido(pid), "APROBADO")

    def test_rechazado_y_luego_aprobado_se_marca_tardio(self):
        _, ref, pid = pedir_con_link("p-reintento")
        pagos.procesar_evento_pago("don-mario", evento(ref, "DECLINED", 5900000, tx_id="5555"))
        _, res = pagos.procesar_evento_pago("don-mario", evento(ref, "APPROVED", 5900000, tx_id="6666"))
        self.assertEqual((res["estado"], res["tardio"]), ("APROBADO", True))

    def test_pago_rechazado(self):
        _, ref, pid = pedir_con_link("p-rechazado")
        _, res = pagos.procesar_evento_pago("don-mario", evento(ref, "DECLINED", 5900000, tx_id="1111"))
        self.assertEqual(res["estado"], "RECHAZADO")
        self.assertEqual(db.estado_pedido(pid), "RECHAZADO")
        self.assertIn("no fue aprobado", textos.texto_resultado_pago(res))

    def test_link_vencido_expira_pero_un_pago_tardio_se_acepta(self):
        _, ref, pid = pedir_con_link("p-tardio")
        with db.db() as con:
            con.execute("UPDATE pedidos SET creado='2026-01-01T00:00:00+00:00' WHERE id=?", (pid,))
        pagos.expirar_pedidos_vencidos()
        self.assertEqual(db.estado_pedido(pid), "EXPIRADO")
        _, res = pagos.procesar_evento_pago("don-mario", evento(ref, "APPROVED", 5900000, tx_id="2222"))
        self.assertEqual((res["estado"], res["tardio"]), ("APROBADO", True))

    def test_casos_raros(self):
        self.assertIsNone(pagos.procesar_evento_pago("don-mario", evento("no-es-nuestra", "APPROVED", 100))[1])
        self.assertEqual(pagos.procesar_evento_pago("don-mario", {})[0], 400)
        self.assertEqual(pagos.procesar_evento_pago("no-existe", evento("x", "APPROVED", 1))[0], 404)


if __name__ == "__main__":
    unittest.main()
