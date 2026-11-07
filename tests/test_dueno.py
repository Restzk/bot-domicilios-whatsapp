import unittest
from unittest import mock

from werkzeug.security import generate_password_hash

from app import crear_app
from bot import db, flujo
from tests.test_app import mensaje_de_meta, firmado
from tests.test_flujo import VIERNES_7PM, conversar, ultimo_pedido

DUENO = "573000000001"


def del_dueno(texto):
    data = mensaje_de_meta("text", text={"body": texto})
    data["entry"][0]["changes"][0]["value"]["messages"][0]["from"] = DUENO
    return firmado(data)


class TestComandosDelDueno(unittest.TestCase):
    def setUp(self):
        self.c = crear_app().test_client()
        db.guardar_pin_dueno("don-mario", generate_password_hash("482915"))
        db.desbloquear_dueno("don-mario", 1)  # estas pruebas son de los comandos, no del PIN (ver test_seguridad)

    def enviados(self, texto):
        with mock.patch("bot.whatsapp.enviar") as enviar:
            self.c.post("/webhook", **del_dueno(texto))
        return [(c.args[1], c.args[2]) for c in enviar.call_args_list]

    def test_pagado_confirma_transferencia_y_avisa_al_cliente(self):
        tel = "d-transf"
        conversar(tel, ["hola", "3", "2", "0", "ana", "1", "Calle 10 #5-20", "2", "si"])
        pid = ultimo_pedido(tel)["id"]
        enviados = self.enviados(f"pagado {pid}")
        self.assertEqual(db.estado_pedido(pid), "APROBADO")
        self.assertIn(tel, [to for to, _ in enviados])                       # al cliente
        self.assertIn("marcado como pagado", dict(enviados)[DUENO])           # respuesta al dueño
        self.assertIn("no está esperando pago", dict(self.enviados(f"pagado {pid}"))[DUENO])  # no se repite

    def test_rechazar_y_pedido_que_no_existe(self):
        tel = "d-rechazo"
        conversar(tel, ["hola", "3", "2", "0", "ana", "1", "Calle 10 #5-20", "2", "si"])
        pid = ultimo_pedido(tel)["id"]
        self.enviados(f"rechazar {pid}")
        self.assertEqual(db.estado_pedido(pid), "RECHAZADO")
        self.assertIn("No encuentro", dict(self.enviados("pagado 999999"))[DUENO])

    def test_al_rechazar_o_cancelar_el_cliente_sabe_como_hablar_con_una_persona(self):
        for comando, tel in (("rechazar", "d-asesor-1"), ("cancelar", "d-asesor-2")):
            conversar(tel, ["hola", "3", "2", "0", "ana", "1", "Calle 10 #5-20", "2", "si"])
            aviso = dict(self.enviados(f"{comando} {ultimo_pedido(tel)['id']}"))[tel]
            self.assertIn("*asesor*", aviso)
            self.assertNotIn("responde aquí", aviso)  # lo leería el bot, no una persona
            self.assertIn("Ya le avisamos", conversar(tel, ["asesor"]))

    def test_pausa_y_reanudar(self):
        self.enviados("pausa")
        self.assertIn("no estamos recibiendo pedidos", conversar("d-pausa", ["hola"]))
        self.assertIn("PAUSA", dict(self.enviados("pedidos"))[DUENO])
        self.enviados("reanudar")
        self.assertIn("Bienvenido", conversar("d-pausa", ["hola"]))

    def test_un_cliente_no_puede_usar_comandos(self):
        tel = "d-tramposo"
        conversar(tel, ["hola", "3", "2", "0", "ana", "1", "Calle 10 #5-20", "2", "si"])
        pid = ultimo_pedido(tel)["id"]
        flujo.handle_message("don-mario", tel, "hola", VIERNES_7PM)
        flujo.handle_message("don-mario", tel, f"pagado {pid}", VIERNES_7PM)
        self.assertEqual(db.estado_pedido(pid), "PENDIENTE")
        with mock.patch("bot.whatsapp.enviar"):
            self.c.post("/webhook", **firmado(mensaje_de_meta("text", text={"body": "pausa"})))
        self.assertFalse(db.esta_pausado("don-mario"))

    def test_el_dueno_puede_probar_el_bot_como_cliente(self):
        # El webhook usa la hora real: sin esto la prueba fallaba los lunes (el negocio de ejemplo cierra)
        with mock.patch("bot.horario.esta_abierto", return_value=True):
            self.assertIn("Bienvenido", dict(self.enviados("hola"))[DUENO])


class TestSpam(unittest.TestCase):
    def mandar(self, cuantos, telefono):
        c = crear_app().test_client()
        with mock.patch("bot.whatsapp.enviar") as enviar:
            for _ in range(cuantos):
                data = mensaje_de_meta("text", text={"body": "1"})
                data["entry"][0]["changes"][0]["value"]["messages"][0]["from"] = telefono
                c.post("/webhook", **firmado(data))
        return enviar.call_count

    def test_rafaga_de_mensajes_se_corta(self):
        from bot import antispam
        self.assertEqual(self.mandar(25, "573005550000"), antispam.MAX_EN_RAFAGA)  # el resto se ignora

    def test_tambien_hay_limite_por_minuto(self):
        from bot import antispam
        # Sin el límite de ráfaga (como si escribiera despacio), el de 20 por minuto sigue frenando
        with mock.patch.object(antispam, "MAX_EN_RAFAGA", 1000):
            self.assertEqual(self.mandar(25, "573005550001"), antispam.MAX_POR_MINUTO)

    def test_el_dueno_no_tiene_limite(self):
        self.assertEqual(self.mandar(12, DUENO), 12)


if __name__ == "__main__":
    unittest.main()
