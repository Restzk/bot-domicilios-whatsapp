"""Pruebas de la carta virtual: el cliente elige todo en una página y el bot sigue con nombre, barrio y dirección.
Lo importante: la página no puede inventar precios ni productos, un link vencido o reemplazado no sirve, y sin
URL_PUBLICA (o con la carta apagada) el bot sigue pidiendo por el chat como siempre."""
import os
import re
import unittest
from unittest import mock

from app import crear_app
from bot import carta, db, flujo, whatsapp
from tests.test_flujo import VIERNES_7PM
from tests.test_recoger_fudo import crear_negocio, pedido_de

URL = "https://bot.ejemplo.com"
MENU = {
    1: {"nombre": "Hamburguesa", "precio": 20000, "categoria": "Comidas",
        "adiciones": [{"nombre": "Tocineta", "precio": 3000}, {"nombre": "Queso", "precio": 2000}]},
    2: {"nombre": "Gaseosa", "precio": 4000, "categoria": "Bebidas"},
    3: {"nombre": "Helado", "precio": 8000, "categoria": "Postres", "incluidas": 1,
        "adiciones": [{"nombre": "Chispas", "precio": 1000}, {"nombre": "Fresa", "precio": 2500}]},
    4: {"nombre": "Hawaiana · Porción", "precio": 7000, "categoria": "Pizza Porción"},
}


def decir(negocio_id, telefono, texto):
    return flujo.handle_message(negocio_id, telefono, texto, VIERNES_7PM)


def token_de(respuesta):
    return re.search(r"/carta/([A-Za-z0-9_-]+)", respuesta.url).group(1)


@mock.patch.dict(os.environ, {"URL_PUBLICA": URL})
class TestCarta(unittest.TestCase):
    def setUp(self):
        self.n = crear_negocio("fx-carta", menu=MENU, carta={"activo": True, "numero": "573001112233"},
                               horario={d: ("00:00", "00:00") for d in range(7)})
        self.app = crear_app()
        self.cliente = self.app.test_client()
        self.enviados = []
        parche = mock.patch.object(whatsapp, "enviar", side_effect=lambda p, t, m: self.enviados.append((t, m)))
        parche.start()
        self.addCleanup(parche.stop)

    def link(self, telefono, tipo="1"):
        decir("fx-carta", telefono, "hola")
        r = decir("fx-carta", telefono, tipo)
        self.assertIsInstance(r, whatsapp.ConBoton)
        return token_de(r)

    def mandar(self, token, items):
        return self.cliente.post(f"/carta/{token}", json={"items": items})

    # -------------------------------------------------- el link
    def test_despues_de_domicilio_manda_el_boton_de_la_carta(self):
        decir("fx-carta", "ca-1", "hola")
        r = decir("fx-carta", "ca-1", "1")
        self.assertIsInstance(r, whatsapp.ConBoton)
        self.assertEqual(r.boton, "Ver la carta")
        self.assertTrue(r.url.startswith(URL + "/carta/"))
        self.assertIn("Enviar pedido", r.cuerpo)
        self.assertIn(r.url, str(r))  # si el botón no sale, el link va escrito
        self.assertEqual(db.cargar_sesion("fx-carta", "ca-1")["estado"], "CARTA")

    def test_la_base_guarda_solo_la_huella_del_token(self):
        token = self.link("ca-2")
        with db.db() as con:
            guardados = [f["token"] for f in con.execute("SELECT token FROM cartas")]
        self.assertNotIn(token, guardados)
        self.assertIn(carta.huella(token), guardados)

    def test_sin_url_publica_pide_por_el_chat(self):
        with mock.patch.dict(os.environ, {"URL_PUBLICA": ""}):
            decir("fx-carta", "ca-3", "hola")
            r = decir("fx-carta", "ca-3", "1")
        self.assertNotIsInstance(r, whatsapp.ConBoton)
        self.assertEqual(db.cargar_sesion("fx-carta", "ca-3")["estado"], "MENU")

    def test_url_publica_insegura_no_se_usa(self):
        with mock.patch.dict(os.environ, {"URL_PUBLICA": "http://bot.ejemplo.com"}):
            self.assertEqual(carta.url_publica(), "")

    def test_chat_vuelve_a_pedir_por_aqui(self):
        self.link("ca-4")
        r = str(decir("fx-carta", "ca-4", "chat"))
        self.assertIn("pidamos por aquí", r)
        self.assertEqual(db.cargar_sesion("fx-carta", "ca-4")["estado"], "MENU")

    def test_otro_texto_recuerda_el_link(self):
        self.link("ca-5")
        r = decir("fx-carta", "ca-5", "quiero una hamburguesa")
        self.assertIsInstance(r, whatsapp.ConBoton)
        self.assertIn("Ver la carta", r.cuerpo)

    def test_sin_recoger_el_saludo_trae_el_link(self):
        crear_negocio("fx-carta2", menu=MENU, carta={"activo": True}, recoger={"activo": False},
                      horario={d: ("00:00", "00:00") for d in range(7)})
        r = decir("fx-carta2", "ca-6", "hola")
        self.assertIsInstance(r, whatsapp.ConBoton)
        self.assertIn("Bienvenido", r.previo)  # el saludo va antes del botón
        self.assertEqual(db.cargar_sesion("fx-carta2", "ca-6")["estado"], "CARTA")

    # -------------------------------------------------- la página
    def test_pagina_muestra_la_carta_con_seguridad(self):
        token = self.link("ca-7")
        r = self.cliente.get(f"/carta/{token}")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn("Hamburguesa", html)
        self.assertIn("Hawaiana", html)
        self.assertNotIn("Hawaiana · Porción", html)  # el tamaño ya lo dice la sección
        csp = r.headers["Content-Security-Policy"]
        self.assertIn("default-src 'none'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        nonce = re.search(r"'nonce-([^']+)'", csp).group(1)
        self.assertIn(f'<script nonce="{nonce}">', html)
        self.assertEqual(r.headers["Referrer-Policy"], "no-referrer")
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        self.assertNotIn("Set-Cookie", r.headers)

    def test_link_inventado_o_reemplazado_no_sirve(self):
        self.assertEqual(self.cliente.get("/carta/" + "x" * 32).status_code, 410)
        self.assertEqual(self.cliente.get("/carta/corto").status_code, 410)
        viejo = self.link("ca-8")
        nuevo = token_de(decir("fx-carta", "ca-8", "carta"))
        self.assertEqual(self.cliente.get(f"/carta/{viejo}").status_code, 410)
        self.assertEqual(self.mandar(viejo, [{"num": 2, "cantidad": 1}]).status_code, 410)
        self.assertEqual(self.cliente.get(f"/carta/{nuevo}").status_code, 200)

    def test_link_vencido_no_sirve(self):
        token = self.link("ca-9")
        with db.db() as con:
            con.execute("UPDATE cartas SET creado='2000-01-01T00:00:00'")
        self.assertEqual(self.cliente.get(f"/carta/{token}").status_code, 410)

    def test_la_pagina_no_puede_colar_datos_raros(self):
        token = self.link("ca-10")
        malos = [
            [],                                                   # vacío
            [{"num": 99, "cantidad": 1}],                         # no existe
            [{"num": True, "cantidad": 1}],                       # bool como producto
            [{"num": 2, "cantidad": True}],                       # bool como cantidad
            [{"num": 2, "cantidad": 0}], [{"num": 2, "cantidad": -3}], [{"num": 2, "cantidad": 1000}],
            [{"num": 2, "cantidad": 1.5}],
            [{"num": 2, "cantidad": 1}, {"num": 2, "cantidad": 1}],  # repetido
            [{"num": 1, "cantidad": 1, "adiciones": [5]}],         # adición que no existe
            [{"num": 1, "cantidad": 1, "adiciones": [-1]}],
            [{"num": 1, "cantidad": 1, "adiciones": "0"}],
            [{"num": 2, "cantidad": 1, "precio": 1}, "basura"],
        ]
        for items in malos:
            with self.subTest(items=items):
                self.assertEqual(self.mandar(token, items).status_code, 400)
        self.assertEqual(self.cliente.post(f"/carta/{token}", data="no es json").status_code, 400)
        self.assertEqual(db.cargar_sesion("fx-carta", "ca-10")["carrito"], {})

    def test_agotado_no_se_puede_pedir(self):
        token = self.link("ca-11")
        db.marcar_agotado("fx-carta", 2, True)
        self.addCleanup(db.marcar_agotado, "fx-carta", 2, False)
        r = self.mandar(token, [{"num": 2, "cantidad": 1}])
        self.assertEqual(r.status_code, 400)
        self.assertIn("agot", r.get_json()["error"])

    # -------------------------------------------------- después de enviar
    def test_pedido_completo_desde_la_carta(self):
        token = self.link("ca-12")
        r = self.mandar(token, [{"num": 1, "cantidad": 2, "adiciones": [0]}, {"num": 2, "cantidad": 1},
                                {"num": 3, "cantidad": 1, "adiciones": [0, 1]}])
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["ok"])
        self.assertEqual(r.get_json()["volver"], "https://wa.me/573001112233")
        telefono, mensaje = self.enviados[-1]
        self.assertEqual(telefono, "ca-12")
        mensaje = str(mensaje)
        self.assertIn("Recibí tu pedido", mensaje)
        self.assertIn("2 x Hamburguesa (+ Tocineta) = $46.000", mensaje)
        # helado: la adición más cara (fresa) va incluida, se cobran las chispas
        self.assertIn("$9.000", mensaje)
        self.assertIn("Subtotal: $59.000", mensaje)
        self.assertIn("¿A nombre de quién va el pedido?", mensaje)
        self.assertIn("zona", str(decir("fx-carta", "ca-12", "Ana")).lower())
        self.assertIn("dirección", str(decir("fx-carta", "ca-12", "1")))
        self.assertIn("¿Cómo prefieres pagar?", str(decir("fx-carta", "ca-12", "Calle 1 # 2-3")))
        decir("fx-carta", "ca-12", "1")      # efectivo
        decir("fx-carta", "ca-12", "exacto")
        decir("fx-carta", "ca-12", "si")
        p = pedido_de("ca-12")
        self.assertIsNotNone(p)
        self.assertEqual(p["total"], 59000 + 3000)
        # ya confirmó: el link no recibe más pedidos
        self.assertEqual(self.mandar(token, [{"num": 2, "cantidad": 1}]).status_code, 410)

    def test_recoger_salta_barrio_y_direccion(self):
        token = self.link("ca-13", tipo="2")
        self.mandar(token, [{"num": 2, "cantidad": 3}])
        self.assertIn("¿Cómo prefieres pagar?", str(decir("fx-carta", "ca-13", "Luis")))

    def test_carta_cambia_el_pedido_antes_de_confirmar(self):
        token = self.link("ca-14")
        self.mandar(token, [{"num": 2, "cantidad": 1}])
        decir("fx-carta", "ca-14", "Ana")
        r = decir("fx-carta", "ca-14", "carta")
        self.assertIsInstance(r, whatsapp.ConBoton)
        self.assertEqual(db.cargar_sesion("fx-carta", "ca-14")["estado"], "ZONA")  # sigue donde iba
        nuevo = token_de(r)
        html = self.cliente.get(f"/carta/{nuevo}").get_data(as_text=True)
        self.assertIn('"cantidad": 1', html)  # la página arranca con lo que ya había elegido
        self.mandar(nuevo, [{"num": 1, "cantidad": 1}])
        s = db.cargar_sesion("fx-carta", "ca-14")
        self.assertEqual(s["carrito"], {1: 1})
        self.assertEqual(s["estado"], "ZONA")  # ya tenía nombre: sigue con el barrio
        self.assertIn("Recibí tu pedido", str(self.enviados[-1][1]))

    def test_carta_apagada_por_el_dueno(self):
        token = self.link("ca-15")
        crear_negocio("fx-carta", menu=MENU, carta={"activo": False}, horario={d: ("00:00", "00:00") for d in range(7)})
        self.assertEqual(self.cliente.get(f"/carta/{token}").status_code, 410)
        r = str(decir("fx-carta", "ca-15", "lo que sea"))
        self.assertEqual(db.cargar_sesion("fx-carta", "ca-15")["estado"], "MENU")
        self.assertIn("pidamos por aquí", r)


class TestBotonWhatsApp(unittest.TestCase):
    def test_boton_y_saludo_largo(self):
        enviados = []
        m = "x" * 1020 + carta.mensaje("Toca el botón", "https://bot.ejemplo.com/carta/abc")
        self.assertEqual(m.previo, "x" * 1020)
        with mock.patch.object(whatsapp, "_mandar", side_effect=lambda p, t, c: enviados.append(c) or True):
            whatsapp.enviar("P", "57300", m)
        self.assertEqual(enviados[0]["type"], "text")  # el saludo primero, solo
        self.assertEqual(enviados[1]["interactive"]["type"], "cta_url")
        self.assertEqual(enviados[1]["interactive"]["body"]["text"], "Toca el botón")

    def test_mensaje_corto_va_en_uno(self):
        enviados = []
        m = "Hola\n\n" + carta.mensaje("Toca el botón", "https://bot.ejemplo.com/carta/abc")
        with mock.patch.object(whatsapp, "_mandar", side_effect=lambda p, t, c: enviados.append(c) or True):
            whatsapp.enviar("P", "57300", m)
        self.assertEqual(len(enviados), 1)
        self.assertEqual(enviados[0]["interactive"]["body"]["text"], "Hola\n\nToca el botón")
        self.assertEqual(enviados[0]["interactive"]["action"]["parameters"]["display_text"], "Ver la carta")
