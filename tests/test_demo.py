"""Pruebas de la demostración en el navegador (bot/demo.py)."""
import re
import unittest
from unittest import mock

from app import crear_app
from bot import config, db, demo

LLAVES = {"DEMO": "1", "DEMO_WOMPI_PUBLIC": "pub_test_DEMO", "DEMO_WOMPI_INTEGRITY": "demo_integrity",
          "DEMO_WOMPI_EVENTS": "demo_events"}
# categoría Hamburguesas, producto 1, una unidad, sin adiciones (0), terminar (0), "no gracias" a la bebida sugerida (2)
# "1" = domicilio (la demo pregunta primero: ¿domicilio o recoger?)
PRODUCTO_1 = ["hola", "1", "1", "1", "1", "0", "0", "2"]
PEDIDO_CON_LINK = [*PRODUCTO_1, "Ana", "1", "Calle 10 #5-20", "5", "si"]  # 5 = link (1 efectivo ... 4 transferencia)  # 22.000 + 4.000


class TestDemo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.entorno = mock.patch.dict("os.environ", LLAVES)
        cls.entorno.start()
        cls.app = crear_app()

    @classmethod
    def tearDownClass(cls):
        demo.desconectar_buzon()  # WhatsApp vuelve a la normalidad para las demás pruebas
        cls.entorno.stop()

    def setUp(self):
        demo.reiniciar()
        self.c = self.app.test_client()
        # Las pruebas escriben mucho más rápido que una persona: el anti-spam se prueba aparte, más abajo
        self.sin_antispam = mock.patch("bot.antispam.es_spam", return_value=False)
        self.sin_antispam.start()
        self.addCleanup(self.sin_antispam.stop)

    def tearDown(self):
        demo.reiniciar()  # no deja pedidos de la demo que puedan mezclarse con otras pruebas

    def cliente(self, *mensajes):
        for m in mensajes:
            self.c.post("/demo/cliente", json={"texto": m})

    def chat(self, cual):
        return [m for m in self.c.get("/demo/mensajes").get_json() if m["chat"] == cual]

    def link_de_pago(self):
        texto = " ".join(m["texto"] for m in self.chat("cliente"))
        return re.search(r"/demo/pagar/[\w-]+", texto).group()

    def test_datos_que_no_son_texto_se_rechazan_con_400(self):
        # Encontrado con pruebas_de_ataque/datos_raros.py: antes todos estos daban 500 (el servidor se rompía)
        for raro in (123, None, ["hola"], {"x": 1}, True):
            self.assertEqual(self.c.post("/demo/cliente", json={"texto": raro}).status_code, 400, raro)
            self.assertEqual(self.c.post("/demo/dueno", json={"texto": raro}).status_code, 400, raro)
        self.assertEqual(self.c.post("/demo/cliente", json={"texto": "hola", "visible": 5}).status_code, 400)
        self.assertEqual(self.c.post("/demo/cliente", json=["hola"]).status_code, 400)
        self.assertEqual(self.c.post("/demo/cliente", data="no es json").status_code, 400)
        self.assertEqual(self.chat("cliente"), [])  # nada de eso llegó al bot
        self.assertEqual(self.c.post("/demo/cliente", json={"texto": "hola"}).status_code, 200)  # lo normal sigue

    def test_texto_gigante_se_recorta_y_el_vacio_se_ignora(self):
        self.assertEqual(self.c.post("/demo/cliente", json={"texto": ""}).status_code, 200)
        self.assertEqual(self.chat("cliente"), [])
        self.c.post("/demo/cliente", json={"texto": "a" * 5000})
        self.assertLessEqual(len(self.chat("cliente")[0]["texto"]), 500)

    def test_pagina_principal(self):
        r = self.c.get("/demo/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("CELULAR DEL CLIENTE", r.get_data(as_text=True))

    def test_pedido_completo_con_pago_aprobado(self):
        self.cliente(*PEDIDO_CON_LINK)
        link = self.link_de_pago()  # el link de Wompi se cambió por la página de pago de la demo
        self.assertNotIn("checkout.wompi.co", " ".join(m["texto"] for m in self.chat("cliente")))
        pagina = self.c.get(link).get_data(as_text=True)
        self.assertIn("$26.000", pagina)
        self.assertIn("Chapinero · $4.000", pagina)  # muestra el domicilio para que el total cuadre
        resultado = self.c.post(link, data={"resultado": "aprobar"}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("Pago aprobado", resultado)  # tras pagar vuelve a la página (GET)
        self.assertIn("Pago recibido", self.chat("cliente")[-1]["texto"])
        self.assertTrue(any("PEDIDO PAGADO" in m["texto"] for m in self.chat("dueno")))
        # pagar dos veces no hace nada (el link ya no está pendiente)
        self.assertIn("Pago aprobado", self.c.post(link, data={"resultado": "aprobar"}, follow_redirects=True).get_data(as_text=True))

    def test_pago_rechazado(self):
        self.cliente(*PEDIDO_CON_LINK)
        link = self.link_de_pago()
        self.assertIn("Pago rechazado", self.c.post(link, data={"resultado": "rechazar"}, follow_redirects=True).get_data(as_text=True))
        self.assertIn("no fue aprobado", self.chat("cliente")[-1]["texto"])

    def test_tocar_una_lista_muestra_su_titulo_y_avanza(self):
        self.cliente("hola", "1")  # domicilio
        filas = self.chat("cliente")[-1]["filas"]
        hamburguesas = next(f for f in filas if f["title"] == "Hamburguesas")
        self.c.post("/demo/cliente", json={"texto": hamburguesas["id"], "visible": hamburguesas["title"]})
        escrito, respuesta = self.chat("cliente")[-2:]
        self.assertEqual(escrito["texto"], "Hamburguesas")
        self.assertIn("lista:producto:1", [f["id"] for f in respuesta["filas"]])

    def test_dueno_despacha_y_al_cliente_le_llega(self):
        self.cliente(*PRODUCTO_1, "Ana", "1", "Calle 10 #5-20", "1", "exacto", "si")  # efectivo
        self.assertTrue(any("NUEVO PEDIDO" in m["texto"] for m in self.chat("dueno")))
        pedido_id = re.search(r"NUEVO PEDIDO #(\d+)", " ".join(m["texto"] for m in self.chat("dueno"))).group(1)
        self.c.post("/demo/dueno", json={"texto": f"salio {pedido_id}"})
        self.assertIn("va en camino", self.chat("cliente")[-1]["texto"])
        self.c.post("/demo/dueno", json={"texto": "hola"})  # no es un comando
        self.assertIn("ayuda", self.chat("dueno")[-1]["texto"])

    def test_ubicacion_y_comprobante(self):
        self.cliente(*PRODUCTO_1, "Ana", "1")
        self.c.post("/demo/ubicacion")
        self.assertIn("Ubicación recibida", self.chat("cliente")[-1]["texto"])
        self.cliente("Casa azul", "4", "si")  # transferencia
        self.c.post("/demo/comprobante")
        self.assertIn("Recibimos tu comprobante", self.chat("cliente")[-1]["texto"])
        self.assertTrue(any("Foto del comprobante" in m["texto"] for m in self.chat("dueno")))

    def test_panel_del_restaurante_sin_clave_solo_en_modo_demo(self):
        r = self.c.get("/demo/panel", follow_redirects=True)
        self.assertIn("Pedidos por atender", r.get_data(as_text=True))
        with mock.patch.dict("os.environ", {"DEMO": "0"}):  # la misma sesión fuera del modo demo no sirve
            self.assertEqual(self.c.get("/panel/").status_code, 302)

    def test_reiniciar_deja_todo_limpio(self):
        self.cliente(*PEDIDO_CON_LINK)
        self.c.post("/demo/reiniciar")
        self.assertEqual(self.c.get("/demo/mensajes").get_json(), [])
        with db.db() as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM pedidos WHERE negocio_id='demo'").fetchone()[0], 0)

    def test_antispam_en_la_demo(self):
        self.sin_antispam.stop()  # aquí sí, con la regla real
        from bot import antispam
        for _ in range(antispam.MAX_EN_RAFAGA + 5):
            self.c.post("/demo/cliente", json={"texto": "hola"})
        chat = self.chat("cliente")
        respuestas_del_bot = [m for m in chat if m["de"] == "bot"]
        avisos = [m for m in chat if m["de"] == "sistema"]
        self.assertEqual(len(respuestas_del_bot), antispam.MAX_EN_RAFAGA)  # los demás se ignoran
        self.assertEqual(len(avisos), 1)  # el aviso sale una sola vez por ráfaga, no por cada mensaje
        self.assertIn("anti-spam", avisos[0]["texto"])
        self.c.post("/demo/ubicacion")  # los botones de ubicación y comprobante también cuentan
        self.assertNotEqual(self.chat("cliente")[-1]["de"], "bot")
        demo.reiniciar()  # reiniciar la demo también limpia el contador
        self.c.post("/demo/cliente", json={"texto": "hola"})
        self.assertEqual(self.chat("cliente")[-1]["de"], "bot")
        self.sin_antispam.start()

    def test_el_dueno_de_la_demo_no_tiene_limite(self):
        self.sin_antispam.stop()
        for _ in range(15):
            self.c.post("/demo/dueno", json={"texto": "pedidos"})
        self.assertEqual(len([m for m in self.chat("dueno") if m["de"] == "bot"]), 15)
        self.sin_antispam.start()

    def test_solo_desde_este_computador(self):
        self.assertEqual(self.c.get("/demo/", environ_base={"REMOTE_ADDR": "10.0.0.5"}).status_code, 404)

    def test_no_toca_otros_restaurantes(self):
        self.assertIn("don-mario", config.NEGOCIOS)
        demo.reiniciar()
        self.assertIn("don-mario", config.NEGOCIOS)


class TestSinModoDemo(unittest.TestCase):
    def test_la_demo_no_existe_en_el_servidor_real(self):
        self.assertEqual(crear_app().test_client().get("/demo/").status_code, 404)


if __name__ == "__main__":
    unittest.main()
