"""Pruebas de la carta web: el link firmado, lo que se puede (y no) mandar, y que el pedido siga bien por WhatsApp."""
import json
import os
import re
import time
import unittest
from unittest import mock

from itsdangerous import URLSafeTimedSerializer

from app import crear_app
from bot import carta, config, db, flujo, negocios, whatsapp
from bot.calculos import items_del_carrito, subtotal, total
from tests.test_listas import Base, TELEFONO

URL = "https://bot.ejemplo.com"
MENU = {
    1: {"nombre": "Hawaiana · Junior", "precio": 32000, "categoria": "Junior", "mitades": True,
        "adiciones": [{"nombre": "Queso", "precio": 8500}, {"nombre": "Maíz", "precio": 5000}]},
    2: {"nombre": "Pepperoni · Junior", "precio": 34000, "categoria": "Junior", "mitades": True},
    3: {"nombre": "Napolitana · Junior", "precio": 32000, "categoria": "Junior", "mitades": True},
    4: {"nombre": "Helado", "precio": 9000, "categoria": "Helados", "bolas": 2, "sabores": ["Vainilla", "Fresa", "Mora"],
        "adiciones": [{"nombre": "Maní", "precio": 500}, {"nombre": "Oreo", "precio": 700}], "incluidas": 1},
    5: {"nombre": "Gaseosa", "precio": 4000, "categoria": "Bebidas"},
    6: {"nombre": "Pastel de pollo", "precio": 6000, "categoria": "Bebidas", "ingredientes": ["pollo desmechado"]},
}


class BaseCarta(Base):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"URL_PUBLICA": URL})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.preparar(MENU)
        n = negocios.plantilla("Listas", self.NEGOCIO)
        n.update(menu=MENU, horario={d: ("00:00", "00:00") for d in range(7)}, carta_web=True,
                 recoger={"activo": True, "direccion": "Calle 1", "tiempo": "20 min"})
        negocios.guardar(self.NEGOCIO, n)
        db.reiniciar_negocio(self.NEGOCIO, [TELEFONO])
        for k in ("pollo desmechado",):
            db.quitar_ingrediente_agotado(self.NEGOCIO, k)
        self.c = crear_app().test_client()
        self.enviados = []
        p = mock.patch.object(whatsapp, "_mandar", side_effect=lambda ph, to, contenido: self.enviados.append(contenido) or True)
        p.start()
        self.addCleanup(p.stop)

    def saludar(self):
        r = flujo.handle_message(self.NEGOCIO, TELEFONO, "hola")
        self.assertIsInstance(r, whatsapp.ConEnlace)
        self.link = re.search(r"https://\S+/carta/\S+", str(r)).group()
        self.token = self.link.rsplit("/carta/", 1)[1]
        return r

    def enviar(self, items, recoger=None, token=None):
        cuerpo = {"items": items}
        if recoger is not None:
            cuerpo["recoger"] = recoger
        return self.c.post(f"/carta/{token or self.token}/enviar", json=cuerpo)

    def sesion(self):
        return db.cargar_sesion(self.NEGOCIO, TELEFONO)

    def negocio(self):
        return config.NEGOCIOS[self.NEGOCIO]


class TestEnlace(BaseCarta):
    def test_saludo_trae_boton_y_link_firmado(self):
        r = self.saludar()
        self.assertEqual(r.boton, "Ver la carta y pedir")
        self.assertTrue(r.url.startswith(URL + "/carta/"))
        self.assertIn("*chat*", r)
        self.assertEqual(carta.leer_token(self.token)[1], TELEFONO)

    def test_se_manda_como_boton_con_https(self):
        r = self.saludar()
        whatsapp.enviar("x", TELEFONO, r)
        self.assertEqual(self.enviados[-1]["interactive"]["type"], "cta_url")
        self.assertEqual(self.enviados[-1]["interactive"]["action"]["parameters"]["url"], r.url)

    def test_si_el_boton_falla_sale_el_link_en_texto(self):
        r = self.saludar()
        with mock.patch.dict(os.environ, {"URL_PUBLICA": "http://localhost:5000"}):
            r = flujo.handle_message(self.NEGOCIO, TELEFONO, "hola")
        whatsapp.enviar("x", TELEFONO, r)
        self.assertEqual(self.enviados[-1]["type"], "text")
        self.assertIn("http://localhost:5000/carta/", self.enviados[-1]["text"]["body"])

    def test_sin_url_publica_o_apagada_se_pide_por_el_chat(self):
        with mock.patch.dict(os.environ, {"URL_PUBLICA": ""}):
            self.assertNotIsInstance(flujo.handle_message(self.NEGOCIO, TELEFONO, "hola"), whatsapp.ConEnlace)
        n = self.negocio()
        negocios.guardar(self.NEGOCIO, {**n, "carta_web": False})
        self.assertNotIsInstance(flujo.handle_message(self.NEGOCIO, TELEFONO, "hola"), whatsapp.ConEnlace)

    def test_token_manipulado_o_vencido(self):
        self.saludar()
        self.assertIsNone(carta.leer_token(self.token[:-2] + "xx"))
        self.assertIsNone(carta.leer_token("basura"))
        ajeno = URLSafeTimedSerializer("otra-clave-que-no-es-la-del-bot-xxxxxxxxxxxxxxx", salt=carta.SAL).dumps(
            [self.NEGOCIO, TELEFONO, "x"])
        self.assertIsNone(carta.leer_token(ajeno))
        with mock.patch("itsdangerous.timed.time.time", return_value=time.time() + carta.VIGENCIA + 60):
            self.assertIsNone(carta.leer_token(self.token))
        self.assertEqual(self.c.get(f"/carta/{self.token}x").status_code, 410)
        self.assertEqual(self.enviar([{"num": 5, "cantidad": 1}], token="falso").status_code, 410)

    def test_pagina_y_datos(self):
        self.saludar()
        r = self.c.get(f"/carta/{self.token}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("script-src 'self'", r.headers["Content-Security-Policy"])
        self.assertEqual(r.headers["Referrer-Policy"], "no-referrer")
        self.assertIn("no-store", r.headers["Cache-Control"])
        self.assertNotIn("Set-Cookie", r.headers)  # página pública: sin cookies
        with self.c.get("/carta-archivos/carta.js") as js:
            self.assertEqual(js.status_code, 200)
        d = self.c.get(f"/carta/{self.token}/datos").get_json()
        self.assertEqual(d["estado"], "ok")
        self.assertEqual([c["nombre"] for c in d["categorias"]], ["Junior", "Helados", "Bebidas"])
        hawaiana = d["categorias"][0]["productos"][0]
        self.assertEqual([m["num"] for m in hawaiana["mitades"]], [2, 3])
        helado = d["categorias"][1]["productos"][0]
        self.assertEqual((helado["bolas"], helado["incluidas"]), (2, 1))
        self.assertTrue(d["recoger"] and d["abierto"])

    def test_datos_refleja_agotados_y_ingredientes(self):
        self.saludar()
        db.marcar_agotado(self.NEGOCIO, 5, True)
        self.addCleanup(db.marcar_agotado, self.NEGOCIO, 5, False)
        db.marcar_ingrediente_agotado(self.NEGOCIO, "pollo desmechado", "carne")
        d = self.c.get(f"/carta/{self.token}/datos").get_json()
        prod = {p["num"]: p for c in d["categorias"] for p in c["productos"]}
        self.assertTrue(prod[5]["agotado"])
        self.assertIn("con carne en vez de pollo desmechado", prod[6]["cambio"])

    def test_link_viejo_tras_nuevo_hola(self):
        self.saludar()
        viejo = self.token
        self.saludar()
        self.assertEqual(self.c.get(f"/carta/{viejo}/datos").status_code, 410)
        self.assertEqual(self.c.get(f"/carta/{self.token}/datos").status_code, 200)


class TestEnvio(BaseCarta):
    def setUp(self):
        super().setUp()
        self.saludar()

    def test_pedido_completo_llega_a_whatsapp_y_sigue_el_flujo(self):
        r = self.enviar([
            {"num": 1, "cantidad": 2, "extras": [0], "mitad": 2},
            {"num": 4, "cantidad": 1, "extras": [0, 1], "sabores": ["Vainilla", "Mora"]},
            {"num": 5, "cantidad": 3},
        ])
        self.assertEqual((r.status_code, r.get_json()["estado"]), (200, "ok"))
        s = self.sesion()
        self.assertEqual(s["carrito"], {1: 2, 4: 1, 5: 3})
        self.assertEqual(s["estado"], "NOMBRE")
        self.assertNotIn("carta_web", s)
        n = self.negocio()
        # mitad y mitad = la más cara (34.000) + queso 8.500 = 42.500 x2; helado: el topping más caro es el incluido
        # (700 gratis) + 500; gaseosas 4.000 x3
        self.assertEqual(subtotal(n, s), 42500 * 2 + (9000 + 500) + 12000)
        item = items_del_carrito(n, s)[0]
        self.assertEqual(item["mitad"], "Pepperoni · Junior")
        self.assertEqual(items_del_carrito(n, s)[1]["sabores"], ["Vainilla", "Mora"])
        texto = self.enviados[-1]["text"]["body"]
        self.assertIn("Recibí tu pedido", texto)
        self.assertIn("2 x Hawaiana / Pepperoni · Junior", texto)
        self.assertIn("¿A nombre de quién va el pedido?", texto)

    def test_el_chat_sigue_igual_despues_de_la_carta(self):
        self.enviar([{"num": 5, "cantidad": 1}])
        flujo.handle_message(self.NEGOCIO, TELEFONO, "Ana")
        self.assertEqual(self.sesion()["estado"], "ZONA")

    def test_recoger(self):
        self.enviar([{"num": 5, "cantidad": 1}], recoger=True)
        s = self.sesion()
        self.assertTrue(s["recoger"])
        self.assertEqual(total(self.negocio(), s), 4000)  # sin domicilio

    def test_recoger_si_el_local_no_lo_ofrece_se_ignora(self):
        n = self.negocio()
        negocios.guardar(self.NEGOCIO, {**n, "recoger": {"activo": False}})
        self.enviar([{"num": 5, "cantidad": 1}], recoger=True)
        self.assertFalse(self.sesion().get("recoger"))

    def test_doble_toque_no_duplica(self):
        self.assertEqual(self.enviar([{"num": 5, "cantidad": 1}]).get_json()["estado"], "ok")
        n = len(self.enviados)
        r = self.enviar([{"num": 5, "cantidad": 9}])
        self.assertEqual(r.get_json()["estado"], "ya")
        self.assertEqual(self.sesion()["carrito"], {5: 1})
        self.assertEqual(len(self.enviados), n)  # no se mandó otro WhatsApp

    def test_precios_inventados_se_ignoran(self):
        self.enviar([{"num": 5, "cantidad": 1, "precio": 1, "total": 1}])
        self.assertEqual(total(self.negocio(), {**self.sesion(), "recoger": True}), 4000)

    def test_rechaza_datos_raros(self):
        malos = [
            [],
            [{"num": 99, "cantidad": 1}],
            [{"num": "5", "cantidad": 1}],
            [{"num": True, "cantidad": 1}],
            [{"num": 5, "cantidad": 0}],
            [{"num": 5, "cantidad": 21}],
            [{"num": 5, "cantidad": -3}],
            [{"num": 5, "cantidad": 1.5}],
            [{"num": 5, "cantidad": "2"}],
            [{"num": 5, "cantidad": 1}, {"num": 5, "cantidad": 1}],
            [{"num": 1, "cantidad": 1, "extras": [7]}],
            [{"num": 1, "cantidad": 1, "extras": [-1]}],
            [{"num": 1, "cantidad": 1, "extras": [0, 0]}],
            [{"num": 1, "cantidad": 1, "extras": "0"}],
            [{"num": 5, "cantidad": 1, "extras": [0]}],            # no tiene adiciones
            [{"num": 1, "cantidad": 1, "mitad": 4}],               # otra categoría
            [{"num": 1, "cantidad": 1, "mitad": 1}],               # ella misma
            [{"num": 5, "cantidad": 1, "mitad": 2}],               # no admite mitades
            [{"num": 4, "cantidad": 1}],                           # faltan sabores
            [{"num": 4, "cantidad": 1, "sabores": ["Vainilla"]}],
            [{"num": 4, "cantidad": 1, "sabores": ["Vainilla", "Chocolate"]}],
            [{"num": 4, "cantidad": 1, "sabores": ["Vainilla", 3]}],
            [{"num": 5, "cantidad": 1, "sabores": ["Vainilla"]}],  # no lleva sabores
            ["texto"],
            [None],
        ]
        for items in malos:
            with self.subTest(items=items):
                r = self.enviar(items)
                self.assertEqual(r.status_code, 400, r.get_json())
                self.assertEqual(r.get_json()["estado"], "error")
        self.assertEqual(self.sesion()["carrito"], {})
        self.assertTrue(self.sesion()["carta_web"])  # el cliente puede corregir y reenviar con el mismo link

    def test_cuerpo_que_no_es_json_ni_objeto(self):
        for cuerpo in ("hola", "[1]", "null", '{"items": 5}', '{"items": {}}'):
            r = self.c.post(f"/carta/{self.token}/enviar", data=cuerpo, content_type="application/json")
            self.assertEqual(r.status_code, 400, cuerpo)
        r = self.c.post(f"/carta/{self.token}/enviar", data="items=1")  # un formulario cualquiera no vale
        self.assertEqual(r.status_code, 400)

    def test_recoger_no_booleano(self):
        r = self.enviar([{"num": 5, "cantidad": 1}], recoger="si")
        self.assertEqual(r.status_code, 400)

    def test_demasiadas_lineas(self):
        r = self.enviar([{"num": 5, "cantidad": 1}] * (carta.MAX_LINEAS + 1))
        self.assertEqual(r.status_code, 400)

    def test_agotado_se_quita_y_se_avisa(self):
        db.marcar_agotado(self.NEGOCIO, 5, True)
        self.addCleanup(db.marcar_agotado, self.NEGOCIO, 5, False)
        r = self.enviar([{"num": 5, "cantidad": 1}, {"num": 2, "cantidad": 1}])
        self.assertEqual(r.get_json()["quitados"], ["Gaseosa"])
        self.assertEqual(self.sesion()["carrito"], {2: 1})
        self.assertIn("Se agotó mientras elegías: Gaseosa", self.enviados[-1]["text"]["body"])

    def test_todo_agotado_es_error(self):
        db.marcar_agotado(self.NEGOCIO, 5, True)
        self.addCleanup(db.marcar_agotado, self.NEGOCIO, 5, False)
        r = self.enviar([{"num": 5, "cantidad": 1}])
        self.assertEqual(r.status_code, 400)
        self.assertTrue(self.sesion()["carta_web"])

    def test_otra_mitad_agotada(self):
        db.marcar_agotado(self.NEGOCIO, 2, True)
        self.addCleanup(db.marcar_agotado, self.NEGOCIO, 2, False)
        r = self.enviar([{"num": 1, "cantidad": 1, "mitad": 2}])
        self.assertEqual(r.status_code, 400)
        self.assertIn("se agotó", r.get_json()["mensaje"])

    def test_ingrediente_agotado_queda_como_nota(self):
        db.marcar_ingrediente_agotado(self.NEGOCIO, "pollo desmechado", "carne desmechada")
        self.enviar([{"num": 6, "cantidad": 1}])
        extras = items_del_carrito(self.negocio(), self.sesion())[0]["extras"]
        self.assertEqual(extras, [{"nombre": "con carne desmechada en vez de pollo desmechado", "precio": 0}])

    def test_negocio_cerrado_sin_horario_no_recibe(self):
        n = self.negocio()
        negocios.guardar(self.NEGOCIO, {**n, "horario": {}})
        r = self.enviar([{"num": 5, "cantidad": 1}])
        self.assertEqual((r.status_code, r.get_json()["estado"]), (409, "cerrado"))
        self.assertEqual(self.sesion()["carrito"], {})

    def test_pausado_no_recibe(self):
        db.pausar(self.NEGOCIO, True)
        self.addCleanup(db.pausar, self.NEGOCIO, False)
        r = self.enviar([{"num": 5, "cantidad": 1}])
        self.assertEqual(r.get_json()["estado"], "pausado")

    def test_sesion_vencida(self):
        db.borrar_sesion(self.NEGOCIO, TELEFONO)
        r = self.enviar([{"num": 5, "cantidad": 1}])
        self.assertEqual((r.status_code, r.get_json()["estado"]), (410, "vencido"))
        self.assertIsNone(self.sesion())  # no se crea una conversación de la nada

    def test_ya_siguio_por_el_chat_y_usa_el_link_viejo(self):
        flujo.handle_message(self.NEGOCIO, TELEFONO, "chat")
        r = self.enviar([{"num": 5, "cantidad": 1}])
        self.assertEqual(r.get_json()["estado"], "ya")
        self.assertEqual(self.sesion()["carrito"], {})

    def test_sugerencia_se_ofrece_como_siempre(self):
        n = self.negocio()
        negocios.guardar(self.NEGOCIO, {**n, "sugerencias": [5]})
        self.enviar([{"num": 2, "cantidad": 1}])
        self.assertEqual(self.sesion()["estado"], "SUGERENCIA")
        self.assertIn("Gaseosa", self.enviados[-1]["text"]["body"])

    def test_cliente_que_repite_no_pierde_su_nombre(self):
        s = self.sesion()
        s["nombre"] = "Luis"
        db.guardar_sesion(self.NEGOCIO, TELEFONO, s)
        self.enviar([{"num": 5, "cantidad": 1}])
        self.assertEqual(self.sesion()["estado"], "ZONA")


class TestChatConCartaActiva(BaseCarta):
    def test_chat_vuelve_al_menu_de_siempre(self):
        self.saludar()
        r = flujo.handle_message(self.NEGOCIO, TELEFONO, "chat")
        self.assertIn("domicilio", r.lower())  # local con "recoger": primero pregunta eso
        r = flujo.handle_message(self.NEGOCIO, TELEFONO, "1")
        self.assertIn("1. Hawaiana · Junior", r)
        self.assertIn("¿Cuántas", flujo.handle_message(self.NEGOCIO, TELEFONO, "1"))
        self.assertNotIn("carta_web", self.sesion())

    def test_chat_sin_recoger_muestra_el_menu(self):
        negocios.guardar(self.NEGOCIO, {**self.negocio(), "recoger": {"activo": False}})
        self.saludar()
        self.assertIn("1. Hawaiana · Junior", flujo.handle_message(self.NEGOCIO, TELEFONO, "chat"))
        self.assertNotIn("carta_web", self.sesion())

    def test_otro_mensaje_recuerda_el_boton(self):
        self.saludar()
        for texto in ("quiero una pizza", "1", "0", "lista:producto:5"):
            r = flujo.handle_message(self.NEGOCIO, TELEFONO, texto)
            self.assertIsInstance(r, whatsapp.ConEnlace, texto)
        self.assertEqual(self.sesion()["carrito"], {})

    def test_asesor_y_estado_siguen_funcionando(self):
        self.saludar()
        self.assertIn("una persona te contactará", flujo.handle_message(self.NEGOCIO, TELEFONO, "asesor"))

    def test_repetir_con_carta(self):
        self.saludar()
        r = flujo.handle_message(self.NEGOCIO, TELEFONO, "repetir")
        self.assertIn("No encontré un pedido anterior", r)

    def test_flujo_completo_hasta_confirmar(self):
        """De la carta al pedido guardado, sin tocar el menú del chat."""
        negocios.guardar(self.NEGOCIO, {**self.negocio(), "zonas": {1: {"nombre": "Centro", "costo": 3000, "minimo": 0}},
                                         "pagos": {"efectivo": True}})
        self.saludar()
        self.enviar([{"num": 1, "cantidad": 1, "mitad": 3, "extras": [1]}])
        for paso in ("Ana Pérez", "1", "Calle 5 # 6-7", "1", "exacto"):
            r = flujo.handle_message(self.NEGOCIO, TELEFONO, paso)
        self.assertIn("$40.000", str(r))
        r = flujo.handle_message(self.NEGOCIO, TELEFONO, "si")
        pedido = db.pedido_reciente(self.NEGOCIO, TELEFONO)
        self.assertIsNotNone(pedido, r)
        items = json.loads(pedido["items"])
        self.assertEqual(items[0]["mitad"], "Napolitana · Junior")
        self.assertEqual(pedido["total"], 32000 + 5000 + 3000)


if __name__ == "__main__":
    unittest.main()
