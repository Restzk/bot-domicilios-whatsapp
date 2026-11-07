import hashlib
import hmac
import json
import unittest
import uuid
from unittest import mock

from app import crear_app
from bot import db
from tests.test_pagos import evento, pedir_con_link

APP_SECRET = "test_app_secret"


def mensaje_de_meta(tipo, msg_id=None, **extra):
    msg = {"id": msg_id or f"wamid.{uuid.uuid4().hex}", "from": "573009990000", "type": tipo, **extra}
    return {"entry": [{"changes": [{"value": {"metadata": {"phone_number_id": "PHONE_ID_DE_DON_MARIO"},
                                              "messages": [msg]}}]}]}


def firmado(data, secreto=APP_SECRET):
    """Cuerpo y header tal como los manda Meta."""
    cuerpo = json.dumps(data).encode()
    firma = "sha256=" + hmac.new(secreto.encode(), cuerpo, hashlib.sha256).hexdigest()
    return {"data": cuerpo, "content_type": "application/json", "headers": {"X-Hub-Signature-256": firma}}


class TestServidor(unittest.TestCase):
    def setUp(self):
        self.c = crear_app().test_client()

    def test_salud_y_verificacion_de_meta(self):
        self.assertEqual(self.c.get("/salud").status_code, 200)
        ok = self.c.get("/webhook?hub.mode=subscribe&hub.verify_token=mi_token_secreto_de_pruebas_largo_y_aleatorio&hub.challenge=abc")
        self.assertEqual((ok.status_code, ok.get_data(as_text=True)), (200, "abc"))
        self.assertTrue(ok.content_type.startswith("text/plain"))  # nunca como página web
        self.assertEqual(self.c.get("/webhook?hub.mode=subscribe&hub.verify_token=malo").status_code, 403)

    def test_mensaje_de_texto_recibe_respuesta_por_whatsapp(self):
        with mock.patch("bot.whatsapp.enviar") as enviar:
            r = self.c.post("/webhook", **firmado(mensaje_de_meta("text", text={"body": "hola"})))
        self.assertEqual(r.status_code, 200)
        enviar.assert_called_once()
        self.assertEqual(enviar.call_args.args[:2], ("PHONE_ID_DE_DON_MARIO", "573009990000"))

    def test_mensaje_sin_firma_o_con_firma_falsa_se_rechaza(self):
        data = mensaje_de_meta("text", text={"body": "hola"})
        with mock.patch("bot.whatsapp.enviar") as enviar:
            r1 = self.c.post("/webhook", json=data)
            r2 = self.c.post("/webhook", **firmado(data, secreto="otro"))
        self.assertEqual((r1.status_code, r2.status_code), (401, 401))
        enviar.assert_not_called()

    def test_mensaje_repetido_por_meta_se_responde_una_sola_vez(self):
        data = mensaje_de_meta("text", msg_id="wamid.repetido", text={"body": "hola"})
        with mock.patch("bot.whatsapp.enviar") as enviar:
            self.c.post("/webhook", **firmado(data))
            self.c.post("/webhook", **firmado(data))
        self.assertEqual(enviar.call_count, 1)

    def test_error_interno_no_devuelve_500(self):
        with mock.patch("bot.whatsapp.enviar"), mock.patch("bot.flujo.handle_message", side_effect=RuntimeError):
            r = self.c.post("/webhook", **firmado(mensaje_de_meta("text", text={"body": "hola"})))
        self.assertEqual(r.status_code, 200)  # si no, Meta reintenta sin fin

    def test_evento_que_no_es_mensaje_no_rompe(self):
        with mock.patch("bot.whatsapp.enviar") as enviar:
            r = self.c.post("/webhook", **firmado({"entry": [{"changes": [{"value": {"statuses": []}}]}]}))
        self.assertEqual(r.status_code, 200)
        enviar.assert_not_called()

    def test_webhook_de_pagos_avisa_al_cliente_una_sola_vez(self):
        _, ref, pid = pedir_con_link("573007770000")
        with mock.patch("bot.whatsapp.enviar") as enviar:
            r1 = self.c.post("/webhook-pagos/don-mario", json=evento(ref, "APPROVED", 5900000))
            r2 = self.c.post("/webhook-pagos/don-mario", json=evento(ref, "APPROVED", 5900000))
            r3 = self.c.post("/webhook-pagos/don-mario", json=evento(ref, "APPROVED", 5900000, secreto="falso"))
        self.assertEqual((r1.status_code, r2.status_code, r3.status_code), (200, 200, 401))
        al_cliente = [c for c in enviar.call_args_list if c.args[1] == "573007770000"]
        al_dueno = [c for c in enviar.call_args_list if c.args[1] == "573000000001"]
        self.assertEqual((len(al_cliente), len(al_dueno)), (1, 1))  # un aviso a cada uno, no por cada reintento
        self.assertEqual(db.estado_pedido(pid), "APROBADO")


if __name__ == "__main__":
    unittest.main()
