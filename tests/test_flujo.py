import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from bot import db, flujo

Z = ZoneInfo("America/Bogota")
VIERNES_7PM = datetime(2026, 10, 23, 19, 0, tzinfo=Z)
LUNES_3PM = datetime(2026, 10, 19, 15, 0, tzinfo=Z)


def conversar(telefono, mensajes, ahora=VIERNES_7PM):
    respuesta = None
    for m in mensajes:
        respuesta = flujo.handle_message("don-mario", telefono, m, ahora)
    return respuesta


def ultimo_pedido(telefono):
    with db.db() as con:
        return con.execute("SELECT * FROM pedidos WHERE telefono=? ORDER BY id DESC LIMIT 1", (telefono,)).fetchone()


class TestSaludos(unittest.TestCase):
    def test_saludos_comunes_muestran_el_menu(self):
        for i, saludo in enumerate(("Buenas", "buenas tardes!", "Buenas noches", "Buenos días", "buen dia",
                                    "Hola, buenas tardes", "buenas, quiero hacer un pedido", "holaaa")):
            telefono = f"t-saludo-{i}"
            conversar(telefono, ["hola", "0"])  # ya tenía una conversación abierta (sin productos)
            self.assertIn("Bienvenido", conversar(telefono, [saludo]), saludo)

    def test_no_son_saludos(self):
        for texto in ("calle buenavista 12", "buenas calle 10", "carlos", "sin cebolla", "que"):
            self.assertFalse(flujo.es_saludo(texto), texto)

    def test_saludar_a_mitad_del_pedido_no_lo_borra(self):
        conversar("t-saludo-mitad", ["hola", "1", "2"])
        r = conversar("t-saludo-mitad", ["buenas tardes"])
        self.assertIn("Ya estás armando un pedido", r)
        self.assertEqual(db.cargar_sesion("don-mario", "t-saludo-mitad")["carrito"], {1: 2})


class TestHorario(unittest.TestCase):
    def test_cerrado_responde_horario_y_no_crea_sesion(self):
        r = conversar("t-cerrado", ["hola"], LUNES_3PM)
        self.assertIn("cerrados", r)
        self.assertIn("Mar a Jue: 11:00 a 22:00", r)
        self.assertIsNone(db.cargar_sesion("don-mario", "t-cerrado"))

    def test_cierra_mientras_el_cliente_pide(self):
        ok = datetime(2026, 10, 21, 21, 50, tzinfo=Z)
        tarde = datetime(2026, 10, 21, 22, 5, tzinfo=Z)
        conversar("t-cierra", ["hola", "3", "1", "0", "sofia", "1", "Calle 9 #8-7", "1", "exacto"], ok)
        r = conversar("t-cierra", ["si"], tarde)
        self.assertIn("acabamos de cerrar", r)
        self.assertIsNone(ultimo_pedido("t-cierra"))

    def test_horario_que_pasa_de_medianoche(self):
        from bot import config, horario
        n = {**config.NEGOCIOS["don-mario"], "horario": {4: ("18:00", "02:00")}}  # viernes
        self.assertTrue(horario.esta_abierto(n, datetime(2026, 10, 23, 23, 0, tzinfo=Z)))   # viernes 11 pm
        self.assertTrue(horario.esta_abierto(n, datetime(2026, 10, 24, 1, 30, tzinfo=Z)))   # sábado 1:30 am
        self.assertFalse(horario.esta_abierto(n, datetime(2026, 10, 24, 2, 0, tzinfo=Z)))   # sábado 2 am
        self.assertFalse(horario.esta_abierto(n, datetime(2026, 10, 23, 1, 0, tzinfo=Z)))   # viernes 1 am


class TestPedidos(unittest.TestCase):
    def test_pedido_efectivo_con_minimo_de_zona_y_cambio(self):
        tel = "t-efectivo"
        r = conversar(tel, ["hola", "4", "1", "0", "carlos perez", "4"])
        self.assertIn("pedido mínimo es $35.000", r)           # 1 x papas no alcanza el mínimo rural
        conversar(tel, ["agregar", "2", "2", "0", "4", "Vereda El Roble, finca La Palma", "1"])
        r = conversar(tel, ["100 mil"])
        self.assertIn("cambio $18.000", r)
        r = conversar(tel, ["si"])
        self.assertIn("efectivo al recibirlo", r)
        p = ultimo_pedido(tel)
        self.assertEqual((p["total"], p["estado_pago"], p["metodo_pago"]), (82000, "CONTRA_ENTREGA", "efectivo"))

    def test_efectivo_menor_al_total_se_rechaza(self):
        tel = "t-efectivo-bajo"
        r = conversar(tel, ["hola", "1", "1", "0", "luis", "1", "Calle 1 #2-3", "1", "5000"])
        self.assertIn("igual o mayor al total ($31.000)", r)
        self.assertIn("pago exacto", conversar(tel, ["exacto"]))

    def test_textos_raros_no_rompen_el_bot(self):
        tel = "t-raros"
        conversar(tel, ["hola"])
        self.assertIn("No entendí", conversar(tel, ["²"]))      # isdigit() lo aceptaba y int() reventaba
        self.assertIn("No entendí", conversar(tel, ["9" * 5000]))
        self.assertIn("¿Cuántas", conversar(tel, ["1"]))
        self.assertIn("máximo 20", conversar(tel, ["21"]))
        conversar(tel, ["20", "1"])
        self.assertIn("es el máximo", conversar(tel, ["1"]))     # ya lleva 20 de ese producto

    def test_saludo_con_signos_reinicia(self):
        conversar("t-signos", ["hola", "1"])
        self.assertIn("Bienvenido", conversar("t-signos", ["Hola!"]))

    def test_opcion_de_pago_invalida(self):
        r = conversar("t-pago-malo", ["hola", "1", "1", "0", "luis", "1", "Calle 1 #2-3", "9"])
        self.assertIn("No entendí", r)

    def test_transferencia_y_comprobante_por_base_de_datos(self):
        tel = "t-transf"
        r = conversar(tel, ["hola", "3", "2", "0", "ana", "1", "Calle 10 #5-20", "2", "si"])
        self.assertIn("transfiere *$47.000*", r)
        self.assertEqual(ultimo_pedido(tel)["estado_pago"], "PENDIENTE")
        self.assertIn("Recibimos tu comprobante", flujo.recibir_comprobante("don-mario", tel, "media-123"))
        self.assertEqual(ultimo_pedido(tel)["comprobante"], "media-123")
        self.assertIn("No tenemos un pago pendiente", flujo.recibir_comprobante("don-mario", "t-nadie", "m"))


class TestSesiones(unittest.TestCase):
    def test_la_sesion_se_guarda_en_la_base_con_llaves_numericas(self):
        conversar("t-sesion", ["hola", "2", "2"])
        s = db.cargar_sesion("don-mario", "t-sesion")
        self.assertEqual(s["estado"], "MENU")
        self.assertEqual(s["carrito"], {2: 2})  # llaves numéricas, no texto

    def test_la_conversacion_continua_tras_perder_la_memoria_del_proceso(self):
        conversar("t-reinicio", ["hola", "1", "3"])
        # No hay nada en memoria: cada mensaje lee la sesión de la base, como tras reiniciar el servidor
        r = conversar("t-reinicio", ["0"])
        self.assertIn("¿A nombre de quién", r)

    def test_sesion_vencida_se_trata_como_cliente_nuevo(self):
        conversar("t-vencida", ["hola", "1", "1"])
        with db.db() as con:
            con.execute("UPDATE sesiones SET actualizado='2026-01-01T00:00:00+00:00' WHERE telefono='t-vencida'")
        r = conversar("t-vencida", ["1"])
        self.assertIn("Bienvenido", r)

    def test_cancelar_borra_la_sesion(self):
        conversar("t-cancela", ["hola", "1", "2", "0", "ana", "1", "Calle 10 #5-20", "1", "exacto"])
        self.assertIn("cancelé tu pedido", conversar("t-cancela", ["no"]))
        self.assertIsNone(db.cargar_sesion("don-mario", "t-cancela"))


if __name__ == "__main__":
    unittest.main()
