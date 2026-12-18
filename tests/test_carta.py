"""Pruebas de la carta virtual: saludo con botones, el barrio antes de la carta, la página y lo que sigue en el chat.
Lo importante: la página no puede inventar precios ni productos, el link vence en 1 hora y sirve una sola vez, y
sin URL_PUBLICA (o con la carta apagada) el bot sigue pidiendo por el chat como siempre."""
import os
import re
import unittest
from datetime import timedelta
from unittest import mock

from app import crear_app, procesar_mensaje
from bot import carta, db, flujo, whatsapp
from tests.test_flujo import VIERNES_7PM
from tests.test_recoger_fudo import crear_negocio, pedido_de

URL = "https://bot.ejemplo.com"
ABIERTO = {d: ("00:00", "00:00") for d in range(7)}
MENU = {
    1: {"nombre": "Hamburguesa", "precio": 20000, "categoria": "Comidas",
        "adiciones": [{"nombre": "Tocineta", "precio": 3000}, {"nombre": "Queso", "precio": 2000}]},
    2: {"nombre": "Gaseosa", "precio": 4000, "categoria": "Bebidas"},
    3: {"nombre": "Helado", "precio": 8000, "categoria": "Postres", "incluidas": 1,
        "adiciones": [{"nombre": "Chispas", "precio": 1000}, {"nombre": "Fresa", "precio": 2500}]},
    4: {"nombre": "Hawaiana · Porción", "precio": 7000, "categoria": "Pizza Porción"},
}
ZONAS = {1: {"nombre": "Centro", "costo": 3000, "minimo": 15000}}


def decir(negocio_id, telefono, texto, ahora=VIERNES_7PM):
    return flujo.handle_message(negocio_id, telefono, texto, ahora)


def token_de(respuesta):
    return re.search(r"/carta/([A-Za-z0-9_-]+)", respuesta.url).group(1)


def estado(telefono, negocio_id="fx-carta"):
    return db.cargar_sesion(negocio_id, telefono)["estado"]


@mock.patch.dict(os.environ, {"URL_PUBLICA": URL})
class TestCarta(unittest.TestCase):
    def setUp(self):
        self.n = crear_negocio("fx-carta", menu=MENU, zonas=ZONAS, horario=ABIERTO,
                               carta={"activo": True, "numero": "573001112233"})
        self.app = crear_app()
        self.cliente = self.app.test_client()
        self.enviados = []
        parche = mock.patch.object(whatsapp, "enviar", side_effect=lambda p, t, m: self.enviados.append((t, m)))
        parche.start()
        self.addCleanup(parche.stop)
        with db.db() as con:  # los límites de intentos de otras pruebas no cuentan aquí
            con.execute("DELETE FROM intentos_panel WHERE clave LIKE 'carta%'")

    def link(self, telefono, tipo="tipo:domicilio"):
        decir("fx-carta", telefono, "hola")
        r = decir("fx-carta", telefono, tipo)
        if tipo in ("1", "tipo:domicilio"):
            r = decir("fx-carta", telefono, "1")  # el barrio
        self.assertIsInstance(r, whatsapp.ConBoton)
        return token_de(r)

    def mandar(self, token, items):
        return self.cliente.post(f"/carta/{token}", json={"items": items})

    # -------------------------------------------------- el saludo
    def test_saludo_corto_con_tres_botones(self):
        r = decir("fx-carta", "ca-1", "hola")
        self.assertIsInstance(r, whatsapp.ConBotones)
        self.assertIn("Te saludamos desde *Prueba fx-carta*, un gusto atenderte", r.cuerpo)
        self.assertIn("borrar mis datos", r.cuerpo)  # el aviso de datos
        self.assertEqual([i for i, _ in r.botones], ["tipo:domicilio", "tipo:recoger", "tipo:asesor"])
        self.assertTrue(all(len(titulo) <= 20 for _, titulo in r.botones))
        # si Meta no acepta los botones, el texto trae las opciones numeradas
        self.assertIn("1. 🛵 *Domicilio*", str(r))
        self.assertIn("3. 👤 *Hablar con alguien*", str(r))

    def test_escribir_el_numero_tambien_sirve(self):
        decir("fx-carta", "ca-2", "hola")
        self.assertIn("dónde estás", str(decir("fx-carta", "ca-2", "1")))
        self.assertEqual(estado("ca-2"), "ZONA")

    def test_boton_viejo_no_se_cuela_como_dato(self):
        token = self.link("ca-3")
        self.mandar(token, [{"num": 2, "cantidad": 4}])
        r = str(decir("fx-carta", "ca-3", "tipo:domicilio"))  # tocó un botón del saludo viejo
        self.assertIn("ya pasó", r)
        self.assertEqual(db.cargar_sesion("fx-carta", "ca-3")["estado"], "DIRECCION")

    def test_solo_se_aceptan_botones_conocidos(self):
        decir("fx-carta", "ca-4", "hola")
        msg = {"from": "ca-4", "id": "wamid.ca4-raro", "timestamp": "9999999999", "type": "interactive",
               "interactive": {"type": "button_reply", "button_reply": {"id": "Juan Pérez", "title": "x"}}}
        procesar_mensaje(self.n["phone_id"], "fx-carta", msg)
        self.assertEqual(self.enviados, [])
        self.assertEqual(estado("ca-4"), "TIPO")
        msg.update(id="wamid.ca4-bueno", interactive={"type": "button_reply",
                                                       "button_reply": {"id": "tipo:domicilio", "title": "x"}})
        procesar_mensaje(self.n["phone_id"], "fx-carta", msg)
        self.assertEqual(estado("ca-4"), "ZONA")

    def test_hablar_con_alguien_pausa_el_bot_un_rato(self):
        decir("fx-carta", "ca-5", "hola")
        r = str(decir("fx-carta", "ca-5", "tipo:asesor"))
        self.assertIn("Ya le avisamos", r)
        self.assertIn("en silencio", r)
        self.assertIsNone(decir("fx-carta", "ca-5", "hola? alguien?"))  # el bot no contesta encima
        self.assertIsNone(decir("fx-carta", "ca-5", "1"))
        # pasado el tiempo, vuelve a atender
        despues = VIERNES_7PM + flujo.PAUSA_ASESOR + timedelta(minutes=1)
        self.assertIsInstance(decir("fx-carta", "ca-5", "quiero pedir", despues), whatsapp.ConBotones)

    def test_hola_saca_de_la_pausa(self):
        decir("fx-carta", "ca-6", "hola")
        decir("fx-carta", "ca-6", "3")
        self.assertIsInstance(decir("fx-carta", "ca-6", "hola"), whatsapp.ConBotones)

    def test_sin_recoger_no_hay_boton_de_recoger(self):
        crear_negocio("fx-carta2", menu=MENU, zonas=ZONAS, horario=ABIERTO, carta={"activo": True},
                      recoger={"activo": False})
        r = decir("fx-carta2", "ca-7", "hola")
        self.assertEqual([i for i, _ in r.botones], ["tipo:domicilio", "tipo:asesor"])
        self.assertIn("no tenemos pedidos para recoger", str(decir("fx-carta2", "ca-7", "2")))

    # -------------------------------------------------- el barrio antes de la carta
    def test_barrio_primero_y_link_que_avisa_que_vence(self):
        decir("fx-carta", "ca-8", "hola")
        self.assertIn("Centro", str(decir("fx-carta", "ca-8", "tipo:domicilio")))
        r = decir("fx-carta", "ca-8", "1")
        self.assertIsInstance(r, whatsapp.ConBoton)
        self.assertEqual(r.boton, "Ver la carta")
        self.assertIn("domicilio $3.000", r.cuerpo)
        self.assertIn("pedido mínimo $15.000", r.cuerpo)
        self.assertIn("El link vence en 1 hora", r.cuerpo)
        self.assertTrue(r.url.startswith(URL + "/carta/"))
        self.assertIn(r.url, str(r))  # si el botón no sale, el link va escrito
        self.assertEqual(estado("ca-8"), "CARTA")

    def test_zona_sin_cobertura_se_avisa_antes_de_la_carta(self):
        crear_negocio("fx-carta3", menu=MENU, horario=ABIERTO, carta={"activo": True},
                      zonas={1: {"nombre": "Lejos", "costo": 9000, "minimo": 0, "horario": ("06:00", "07:00")}})
        decir("fx-carta3", "ca-9", "hola")
        decir("fx-carta3", "ca-9", "1")
        r = decir("fx-carta3", "ca-9", "1")
        self.assertNotIsInstance(r, whatsapp.ConBoton)
        self.assertIn("Lejos", str(r))
        self.assertEqual(estado("ca-9", "fx-carta3"), "ZONA")

    def test_recoger_va_directo_a_la_carta(self):
        decir("fx-carta", "ca-10", "hola")
        r = decir("fx-carta", "ca-10", "tipo:recoger")
        self.assertIsInstance(r, whatsapp.ConBoton)
        self.assertIn("Lo recoges en el local", r.cuerpo)

    def test_la_base_guarda_solo_la_huella_del_token(self):
        token = self.link("ca-11")
        with db.db() as con:
            guardados = [f["token"] for f in con.execute("SELECT token FROM cartas")]
        self.assertNotIn(token, guardados)
        self.assertIn(carta.huella(token), guardados)

    def test_sin_url_publica_pide_por_el_chat(self):
        with mock.patch.dict(os.environ, {"URL_PUBLICA": ""}):
            r = decir("fx-carta", "ca-12", "hola")
            self.assertNotIsInstance(r, whatsapp.ConBotones)
            r = decir("fx-carta", "ca-12", "1")
        self.assertNotIsInstance(r, whatsapp.ConBoton)
        self.assertEqual(estado("ca-12"), "MENU")

    def test_url_publica_insegura_no_se_usa(self):
        with mock.patch.dict(os.environ, {"URL_PUBLICA": "http://bot.ejemplo.com"}):
            self.assertEqual(carta.url_publica(), "")

    def test_chat_vuelve_a_pedir_por_aqui(self):
        self.link("ca-13")
        self.assertIn("pidamos por aquí", str(decir("fx-carta", "ca-13", "chat")))
        self.assertEqual(estado("ca-13"), "MENU")

    def test_otro_texto_recuerda_el_link(self):
        self.link("ca-14")
        r = decir("fx-carta", "ca-14", "quiero una hamburguesa")
        self.assertIsInstance(r, whatsapp.ConBoton)
        self.assertIn("Ver la carta", r.cuerpo)

    # -------------------------------------------------- la página
    def test_pagina_muestra_la_carta_con_seguridad(self):
        token = self.link("ca-15")
        r = self.cliente.get(f"/carta/{token}")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn("Hamburguesa", html)
        self.assertIn('"zona": "Centro"', html)  # abre con el domicilio ya calculado
        self.assertIn('"vence": "1 hora"', html)
        self.assertIn('og:title', html)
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
        viejo = self.link("ca-16")
        nuevo = token_de(decir("fx-carta", "ca-16", "carta"))
        self.assertEqual(self.cliente.get(f"/carta/{viejo}").status_code, 410)
        self.assertEqual(self.mandar(viejo, [{"num": 2, "cantidad": 4}]).status_code, 410)
        self.assertEqual(self.cliente.get(f"/carta/{nuevo}").status_code, 200)

    def test_link_vence_en_una_hora(self):
        token = self.link("ca-17")
        with db.db() as con:
            con.execute("UPDATE cartas SET creado=?", (db.hace_utc(minutes=59),))
        self.assertEqual(self.cliente.get(f"/carta/{token}").status_code, 200)
        with db.db() as con:
            con.execute("UPDATE cartas SET creado=?", (db.hace_utc(minutes=61),))
        self.assertEqual(self.cliente.get(f"/carta/{token}").status_code, 410)

    @mock.patch.dict(os.environ, {"PROXIES_CONFIABLES": "1"})
    def test_muchos_links_inventados_se_bloquean(self):
        for _ in range(carta.MAX_FALLOS_IP):
            self.cliente.get("/carta/" + "y" * 32)
        token = self.link("ca-18")
        self.assertEqual(self.cliente.get(f"/carta/{token}").status_code, 429)
        self.assertEqual(self.mandar(token, [{"num": 2, "cantidad": 4}]).status_code, 429)

    def test_sin_proxy_configurado_no_se_bloquea_a_todos(self):
        # Sin PROXIES_CONFIABLES todos los clientes se verían con la IP del proxy: no se limita por IP
        with mock.patch.dict(os.environ, {"PROXIES_CONFIABLES": "0"}):
            for _ in range(carta.MAX_FALLOS_IP + 5):
                self.cliente.get("/carta/" + "z" * 32)
            token = self.link("ca-18b")
            self.assertEqual(self.cliente.get(f"/carta/{token}").status_code, 200)

    def test_un_link_no_se_puede_mandar_sin_fin(self):
        token = self.link("ca-18c")
        for _ in range(carta.MAX_ENVIOS_LINK):
            self.mandar(token, [{"num": 2, "cantidad": 1}])  # rechazados: no alcanzan el mínimo
        self.assertEqual(self.mandar(token, [{"num": 2, "cantidad": 4}]).status_code, 429)

    def test_la_pagina_no_puede_colar_datos_raros(self):
        token = self.link("ca-19")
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
            [{"num": 2, "cantidad": 1}],                          # no alcanza el mínimo del barrio
        ]
        for items in malos:
            with self.subTest(items=items):
                self.assertEqual(self.mandar(token, items).status_code, 400)
        self.assertEqual(self.cliente.post(f"/carta/{token}", data="no es json").status_code, 400)
        self.assertEqual(db.cargar_sesion("fx-carta", "ca-19")["carrito"], {})

    def test_minimo_del_barrio_se_explica(self):
        token = self.link("ca-20")
        r = self.mandar(token, [{"num": 2, "cantidad": 1}])
        self.assertIn("pedido mínimo es $15.000 y llevas $4.000", r.get_json()["error"])

    def test_agotado_no_se_puede_pedir(self):
        token = self.link("ca-21")
        db.marcar_agotado("fx-carta", 2, True)
        self.addCleanup(db.marcar_agotado, "fx-carta", 2, False)
        r = self.mandar(token, [{"num": 2, "cantidad": 4}])
        self.assertEqual(r.status_code, 400)
        self.assertIn("agot", r.get_json()["error"])

    # -------------------------------------------------- después de enviar
    def test_pedido_completo_desde_la_carta(self):
        token = self.link("ca-22")
        r = self.mandar(token, [{"num": 1, "cantidad": 2, "adiciones": [0]}, {"num": 2, "cantidad": 1},
                                {"num": 3, "cantidad": 1, "adiciones": [0, 1]}])
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["ok"])
        self.assertEqual(r.get_json()["volver"], "https://wa.me/573001112233")
        telefono, mensaje = self.enviados[-1]
        self.assertEqual(telefono, "ca-22")
        mensaje = str(mensaje)
        self.assertIn("Recibí tu pedido", mensaje)
        self.assertIn("2 x Hamburguesa (+ Tocineta) = $46.000", mensaje)
        self.assertIn("$9.000", mensaje)  # helado: la adición más cara va incluida
        self.assertIn("Subtotal: $59.000", mensaje)
        self.assertIn("¿Cuál es tu dirección?", mensaje)  # ya dijo el barrio: sigue la dirección
        self.assertIn("¿A nombre de quién", str(decir("fx-carta", "ca-22", "Calle 1 # 2-3")))
        self.assertIn("¿Cómo prefieres pagar?", str(decir("fx-carta", "ca-22", "Ana")))  # el nombre, al final
        decir("fx-carta", "ca-22", "1")      # efectivo
        decir("fx-carta", "ca-22", "exacto")
        decir("fx-carta", "ca-22", "si")
        p = pedido_de("ca-22")
        self.assertEqual((p["nombre"], p["total"], p["zona"]), ("Ana", 59000 + 3000, "Centro"))

    def test_el_link_es_de_un_solo_uso(self):
        token = self.link("ca-23")
        self.assertEqual(self.mandar(token, [{"num": 2, "cantidad": 4}]).status_code, 200)
        otra_vez = self.mandar(token, [{"num": 1, "cantidad": 1}])
        self.assertEqual(otra_vez.status_code, 409)
        self.assertIn("Ya recibimos tu pedido", otra_vez.get_json()["error"])
        self.assertEqual(db.cargar_sesion("fx-carta", "ca-23")["carrito"], {2: 4})
        html = self.cliente.get(f"/carta/{token}").get_data(as_text=True)
        self.assertIn("Ya recibimos tu pedido", html)
        self.assertNotIn("“hola”", html)

    def test_link_vencido_pide_escribir_carta_y_no_pierde_el_pedido(self):
        token = self.link("ca-23b")
        self.mandar(token, [{"num": 2, "cantidad": 4}])
        decir("fx-carta", "ca-23b", "carta")  # pidió otro: el primero ya no sirve
        html = self.cliente.get(f"/carta/{token}").get_data(as_text=True)
        self.assertIn("“carta”", html)
        self.assertNotIn("“hola”", html)
        r = decir("fx-carta", "ca-23b", "carta")
        self.assertIn('"cantidad": 4', self.cliente.get(f"/carta/{token_de(r)}").get_data(as_text=True))

    def test_carta_antes_del_barrio_pide_el_barrio(self):
        decir("fx-carta", "ca-23c", "hola")
        decir("fx-carta", "ca-23c", "1")
        r = decir("fx-carta", "ca-23c", "carta")
        self.assertNotIsInstance(r, whatsapp.ConBoton)
        self.assertIn("Primero dime dónde estás", str(r))

    def test_carta_apagada_mientras_elige_el_barrio_sigue_por_el_chat(self):
        decir("fx-carta", "ca-23d", "hola")
        decir("fx-carta", "ca-23d", "1")
        crear_negocio("fx-carta", menu=MENU, zonas=ZONAS, horario=ABIERTO, carta={"activo": False})
        r = decir("fx-carta", "ca-23d", "1")  # el barrio
        self.assertNotIsInstance(r, whatsapp.ConBoton)
        self.assertIn("Mira lo que tenemos", str(r))
        self.assertEqual(estado("ca-23d"), "MENU")

    def test_chat_con_barrio_ya_elegido_no_lo_vuelve_a_preguntar(self):
        self.link("ca-23e")
        decir("fx-carta", "ca-23e", "chat")
        for m in ("2", "4", "0"):  # Gaseosa → 4 unidades → terminar
            r = decir("fx-carta", "ca-23e", m)
        if "¿le agregas" in str(r):
            r = decir("fx-carta", "ca-23e", "2")
        self.assertIn("¿A nombre de quién", str(r))
        r = str(decir("fx-carta", "ca-23e", "Ana"))
        self.assertIn("¿Cuál es tu dirección?", r)  # sin volver a preguntar el barrio
        self.assertIn("Centro", r)
        self.assertIn("¿Cómo prefieres pagar?", str(decir("fx-carta", "ca-23e", "Calle 1 # 2-3")))

    def test_chat_con_barrio_sin_el_minimo_vuelve_a_preguntar(self):
        self.link("ca-23f")
        decir("fx-carta", "ca-23f", "chat")
        for m in ("2", "1", "0"):  # 1 gaseosa: $4.000, no alcanza el mínimo de $15.000
            r = decir("fx-carta", "ca-23f", m)
        if "¿le agregas" in str(r):
            decir("fx-carta", "ca-23f", "2")
        r = str(decir("fx-carta", "ca-23f", "Ana"))
        self.assertIn("pedido mínimo es $15.000", r)
        self.assertEqual(estado("ca-23f"), "ZONA")

    def test_recoger_salta_barrio_y_direccion(self):
        token = self.link("ca-24", tipo="tipo:recoger")
        self.mandar(token, [{"num": 2, "cantidad": 1}])  # sin mínimo: recoge en el local
        self.assertIn("¿A nombre de quién", str(self.enviados[-1][1]))
        self.assertIn("¿Cómo prefieres pagar?", str(decir("fx-carta", "ca-24", "Luis")))

    def test_carta_cambia_el_pedido_antes_de_confirmar(self):
        token = self.link("ca-25")
        self.mandar(token, [{"num": 2, "cantidad": 4}])
        decir("fx-carta", "ca-25", "Calle 1 # 2-3")
        r = decir("fx-carta", "ca-25", "carta")
        self.assertIsInstance(r, whatsapp.ConBoton)
        self.assertEqual(estado("ca-25"), "NOMBRE")  # sigue donde iba
        nuevo = token_de(r)
        html = self.cliente.get(f"/carta/{nuevo}").get_data(as_text=True)
        self.assertIn('"cantidad": 4', html)  # la página arranca con lo que ya había elegido
        self.mandar(nuevo, [{"num": 1, "cantidad": 1}])
        s = db.cargar_sesion("fx-carta", "ca-25")
        self.assertEqual(s["carrito"], {1: 1})
        self.assertEqual(s["estado"], "NOMBRE")  # ya tenía barrio y dirección: falta el nombre
        self.assertIn("Recibí tu pedido", str(self.enviados[-1][1]))

    def test_carta_apagada_por_el_dueno(self):
        token = self.link("ca-26")
        crear_negocio("fx-carta", menu=MENU, zonas=ZONAS, horario=ABIERTO, carta={"activo": False})
        self.assertEqual(self.cliente.get(f"/carta/{token}").status_code, 410)
        self.assertIn("pidamos por aquí", str(decir("fx-carta", "ca-26", "lo que sea")))
        self.assertEqual(estado("ca-26"), "MENU")


class TestListaDeBarrios(unittest.TestCase):
    def test_la_frase_ver_barrios_va_una_vez(self):
        from bot import zonas
        n = {"zonas": {i: {"nombre": f"Barrio {i}", "costo": 3000, "minimo": 0} for i in range(1, 40)}}
        lista = zonas.lista_de_grupos(n, "📍 ¿En qué barrio estás?\n\nEscribe el nombre. O toca *Ver barrios*.")
        self.assertEqual(lista.cuerpo.count("Ver barrios"), 1)


class TestBotonesWhatsApp(unittest.TestCase):
    def mandar(self, mensaje):
        enviados = []
        with mock.patch.object(whatsapp, "_mandar", side_effect=lambda p, t, c: enviados.append(c) or True):
            whatsapp.enviar("P", "57300", mensaje)
        return enviados

    def test_link_y_saludo_largo(self):
        m = "x" * 1020 + carta.mensaje("Toca el botón", "https://bot.ejemplo.com/carta/abc")
        enviados = self.mandar(m)
        self.assertEqual(enviados[0]["type"], "text")  # el saludo primero, solo
        self.assertEqual(enviados[1]["interactive"]["type"], "cta_url")
        self.assertTrue(enviados[1]["interactive"]["body"]["text"].startswith("Toca el botón"))

    def test_link_corto_va_en_uno(self):
        enviados = self.mandar("Hola\n\n" + carta.mensaje("Toca el botón", "https://bot.ejemplo.com/carta/abc"))
        self.assertEqual(len(enviados), 1)
        self.assertIn("vence en 1 hora", enviados[0]["interactive"]["body"]["text"])
        self.assertEqual(enviados[0]["interactive"]["action"]["parameters"]["display_text"], "Ver la carta")

    def test_botones_de_respuesta(self):
        m = whatsapp.ConBotones("texto con números", "¿Cómo?", [("tipo:domicilio", "🛵 Domicilio"),
                                                                  ("tipo:asesor", "Hablar con alguien")])
        enviado = self.mandar(m)[0]
        self.assertEqual(enviado["interactive"]["type"], "button")
        self.assertEqual([b["reply"]["id"] for b in enviado["interactive"]["action"]["buttons"]],
                         ["tipo:domicilio", "tipo:asesor"])

    def test_si_meta_rechaza_los_botones_van_numerados(self):
        enviados = []
        m = whatsapp.ConBotones("1. Domicilio", "¿Cómo?", [("tipo:domicilio", "Domicilio")])
        with mock.patch.object(whatsapp, "_mandar", side_effect=lambda p, t, c: enviados.append(c) or
                               c["type"] == "text"):
            whatsapp.enviar("P", "57300", m)
        self.assertEqual(enviados[-1], {"type": "text", "text": {"body": "1. Domicilio"}})
