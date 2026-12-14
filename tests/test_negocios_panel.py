"""Pruebas de: privacidad (Ley 1581), negocios en la base de datos, panel web y cola."""
import json
import unittest
from unittest import mock

from werkzeug.security import generate_password_hash

from app import crear_app
from bot import cola, config, db, dueno, flujo, negocios, panel
from tests.test_flujo import LUNES_3PM, VIERNES_7PM, conversar, ultimo_pedido

CLAVE = "clave-larga-de-prueba"


def negocio_de_prueba(negocio_id, con_clave=True):
    """Un restaurante aparte para no tocar el de ejemplo que usan las demás pruebas."""
    negocios.guardar(negocio_id, negocios.plantilla(f"Prueba {negocio_id}", negocio_id))
    if con_clave:
        db.guardar_clave_panel(negocio_id, generate_password_hash(CLAVE))
    return config.NEGOCIOS[negocio_id]


def hablar(negocio_id, telefono, mensajes):
    r = None
    for m in mensajes:
        r = flujo.handle_message(negocio_id, telefono, m, VIERNES_7PM)
    return r


class TestPrivacidad(unittest.TestCase):
    def test_aviso_al_inicio_de_cada_conversacion(self):
        self.assertIn("borrar mis datos", conversar("p-aviso", ["hola"]))
        self.assertIn("borrar mis datos", conversar("p-aviso", ["hola"]))      # también al reiniciar
        self.assertNotIn("borrar mis datos", conversar("p-aviso", ["1"]))      # no en cada mensaje

    def test_borrar_datos_anonimiza_sin_cambiar_las_ventas(self):
        demo = {**config.NEGOCIOS["don-mario"], "nombre": "Demo Borrado", "dueno_telefono": None}
        with mock.patch.dict(config.NEGOCIOS, {"demo-b": demo}):
            hablar("demo-b", "p-borra", ["hola", "1", "1", "0", "ana maria", "1", "Calle 10 #5-20", "1", "exacto",
                                         "sin cebolla", "si"])
            with db.db() as con:  # el pedido ya es de hace 2 días: no está activo
                con.execute("UPDATE pedidos SET creado=? WHERE telefono='p-borra'", (db.hace_utc(days=2),))
            antes = dueno.resumen("demo-b", demo, "mes")
            self.assertIn("Responde *BORRAR*", hablar("demo-b", "p-borra", ["borrar mis datos"]))
            self.assertIn("borramos tus datos", hablar("demo-b", "p-borra", ["BORRAR"]))
            self.assertEqual(dueno.resumen("demo-b", demo, "mes"), antes)  # mismas ventas
        with db.db() as con:
            fila = con.execute("SELECT * FROM pedidos WHERE negocio_id='demo-b'").fetchone()
        self.assertEqual((fila["nombre"], fila["direccion"], fila["notas"]), ("(borrado)", "(borrado)", None))
        self.assertTrue(fila["telefono"].startswith("borrado-"))

    def test_no_se_borra_con_un_pedido_en_curso(self):
        conversar("p-activo", ["hola", "3", "2", "0", "ana", "1", "Calle 10 #5-20", "2", "si"])  # transferencia
        conversar("p-activo", ["borrar mis datos"])
        self.assertIn("pedido en curso", conversar("p-activo", ["borrar"]))
        self.assertEqual(ultimo_pedido("p-activo")["nombre"], "Ana")

    def test_hay_que_confirmar(self):
        conversar("p-confirma", ["hola", "1"])
        conversar("p-confirma", ["borrar mis datos"])
        self.assertIn("Sigamos donde íbamos", conversar("p-confirma", ["no, mejor no"]))
        self.assertEqual(db.cargar_sesion("don-mario", "p-confirma")["estado"], "CANTIDAD")


class TestNegociosEnLaBase(unittest.TestCase):
    def test_las_llaves_secretas_no_se_guardan_en_la_base(self):
        filas, _ = db.negocios_guardados()
        datos = dict(filas)["don-mario"]
        self.assertNotIn("test_events_secret", datos)
        self.assertNotIn("test_integrity_secret", datos)
        self.assertEqual(config.NEGOCIOS["don-mario"]["pagos"]["link"]["events_secret"], "test_events_secret")

    def test_ida_y_vuelta_conserva_numeros_y_horario(self):
        n = negocios.desde_json(negocios.a_json(config.NEGOCIOS["don-mario"]))
        self.assertEqual(n["menu"][1]["nombre"], "Pizza Margarita")
        self.assertEqual(n["horario"][4], ("11:00", "23:30"))

    def test_otro_proceso_ve_los_cambios(self):
        n = negocio_de_prueba("n-refresco", con_clave=False)
        cambiado = {**n, "nombre": "Nombre nuevo"}
        db.guardar_negocio("n-refresco", negocios.a_json(cambiado), "9999-01-01T00:00:00")  # "otro proceso"
        negocios.refrescar()
        self.assertEqual(config.NEGOCIOS["n-refresco"]["nombre"], "Nombre nuevo")

    def test_recargar_nunca_deja_la_lista_vacia(self):
        vistos = []
        original_update = dict.update

        class Espia(dict):  # registra cuántos negocios hay en cada paso de la recarga
            def update(self, *a, **k):
                vistos.append(len(self))
                original_update(self, *a, **k)

        espia = Espia(config.NEGOCIOS)
        with mock.patch.object(config, "NEGOCIOS", espia):
            negocios.cargar()
        self.assertTrue(all(n > 0 for n in vistos))  # antes había un clear() que la dejaba en 0
        self.assertIn("don-mario", espia)

    def test_borran_un_producto_mientras_el_cliente_pide(self):
        n = negocio_de_prueba("n-cambia", con_clave=False)
        n = {**n, "menu": {1: {"nombre": "Arepa", "precio": 20000}, 2: {"nombre": "Jugo", "precio": 5000}}}
        negocios.guardar("n-cambia", n)
        hablar("n-cambia", "c-1", ["hola", "1", "1", "0", "luis", "1", "Calle 9 #9-9", "1"])
        negocios.guardar("n-cambia", {**n, "menu": {2: {"nombre": "Jugo", "precio": 5000}}})
        self.assertIn("tu pedido quedó vacío", hablar("n-cambia", "c-1", ["exacto"]))


class TestPanel(unittest.TestCase):
    def setUp(self):
        with db.db() as con:
            con.execute("DELETE FROM intentos_panel")
        self.c = crear_app().test_client()

    def entrar(self, negocio_id, clave=CLAVE):
        self.c.get("/panel/entrar")
        with self.c.session_transaction() as s:
            csrf = s["csrf"]
        r = self.c.post("/panel/entrar", data={"negocio": negocio_id, "clave": clave, "csrf": csrf})
        with self.c.session_transaction() as s:  # al entrar se crea un token nuevo (sesión nueva)
            csrf = s.get("csrf", csrf)
        return r, csrf

    def test_sin_entrar_redirige_y_clave_mala_no_entra(self):
        negocio_de_prueba("pn-login")
        self.assertEqual(self.c.get("/panel/").status_code, 302)
        r, _ = self.entrar("pn-login", "mala")
        self.assertIn("incorrectos", r.get_data(as_text=True))
        r, _ = self.entrar("pn-login")
        self.assertEqual(r.status_code, 302)
        self.assertIn("Pedidos por atender", self.c.get("/panel/").get_data(as_text=True))

    def test_bloqueo_por_intentos_desde_una_ip(self):
        negocio_de_prueba("pn-bloqueo")
        for _ in range(panel.INTENTOS_MAX_IP):
            self.entrar("pn-bloqueo", "mala")
        r, _ = self.entrar("pn-bloqueo")  # ni con la clave buena
        self.assertEqual(r.status_code, 429)

    def test_bloqueo_por_negocio_aunque_cambie_la_ip(self):
        negocio_de_prueba("pn-bloqueo-neg")
        for i in range(panel.INTENTOS_MAX_NEGOCIO):  # atacante que cambia de IP en cada intento
            cliente = crear_app().test_client()
            cliente.get("/panel/entrar", environ_base={"REMOTE_ADDR": f"10.0.0.{i}"})
            with cliente.session_transaction() as s:
                csrf = s["csrf"]
            cliente.post("/panel/entrar", data={"negocio": "pn-bloqueo-neg", "clave": "mala", "csrf": csrf},
                         environ_base={"REMOTE_ADDR": f"10.0.0.{i}"})
        r, _ = self.entrar("pn-bloqueo-neg")
        self.assertEqual(r.status_code, 429)

    def test_con_proxy_se_usa_la_ip_real_del_visitante(self):
        negocio_de_prueba("pn-proxy")
        with mock.patch.dict("os.environ", {"PROXIES_CONFIABLES": "1"}):
            app = crear_app()
        for i in range(panel.INTENTOS_MAX_IP):  # 5 visitantes distintos detrás del mismo proxy
            c = app.test_client()
            c.get("/panel/entrar")
            with c.session_transaction() as s:
                csrf = s["csrf"]
            c.post("/panel/entrar", data={"negocio": f"otro-{i}", "clave": "mala", "csrf": csrf},
                   headers={"X-Forwarded-For": f"200.1.1.{i}"})
        r, _ = self.entrar("pn-proxy")  # un visitante más, con otra IP real: no debe quedar bloqueado
        self.assertEqual(r.status_code, 302)

    def test_formulario_sin_csrf_se_rechaza(self):
        negocio_de_prueba("pn-csrf")
        self.entrar("pn-csrf")
        self.assertEqual(self.c.post("/panel/pausa", data={}).status_code, 400)
        self.assertFalse(db.esta_pausado("pn-csrf"))

    def test_editar_menu_y_agotados(self):
        negocio_de_prueba("pn-menu")
        _, csrf = self.entrar("pn-menu")
        r = self.c.post("/panel/menu", data={"csrf": csrf, "nombre_1": "Bandeja paisa", "precio_1": "32.000",
                                             "agotado_1": "on", "nombre_nuevo": "Limonada", "precio_nuevo": "6000"})
        self.assertEqual(r.status_code, 302)
        menu = config.NEGOCIOS["pn-menu"]["menu"]
        self.assertEqual(menu, {1: {"nombre": "Bandeja paisa", "precio": 32000}, 2: {"nombre": "Limonada", "precio": 6000}})
        self.assertEqual(db.agotados("pn-menu"), {1})

    def test_categorias_del_menu(self):
        negocio_de_prueba("pn-categorias")
        _, csrf = self.entrar("pn-categorias")
        self.c.post("/panel/menu", data={"csrf": csrf, "nombre_1": "Arepa", "precio_1": "3000", "categoria_1": "Para picar",
                                         "nombre_nuevo": "Jugo", "precio_nuevo": "5000", "categoria_nuevo": "Bebidas"})
        menu = config.NEGOCIOS["pn-categorias"]["menu"]
        self.assertEqual((menu[1]["categoria"], menu[2]["categoria"]), ("Para picar", "Bebidas"))
        pagina = self.c.get("/panel/menu").get_data(as_text=True)
        self.assertIn('value="Para picar"', pagina)
        self.assertIn('<option value="Bebidas">', pagina)  # sugiere las que ya existen, para no escribirlas distinto
        self.c.post("/panel/menu", data={"csrf": csrf, "nombre_1": "Arepa", "precio_1": "3000", "categoria_1": "x" * 25,
                                         "nombre_2": "Jugo", "precio_2": "5000"})
        self.assertEqual(config.NEGOCIOS["pn-categorias"]["menu"][1]["categoria"], "Para picar")  # no se guardó

    def test_precio_invalido_no_guarda_nada(self):
        negocio_de_prueba("pn-error")
        _, csrf = self.entrar("pn-error")
        self.c.post("/panel/menu", data={"csrf": csrf, "nombre_1": "X", "precio_1": "gratis", "agotado_1": "on"})
        self.assertEqual(config.NEGOCIOS["pn-error"]["menu"][1]["precio"], 10000)
        self.assertEqual(db.agotados("pn-error"), set())

    def test_datos_del_negocio_y_phone_id_intocable(self):
        negocio_de_prueba("pn-datos")
        _, csrf = self.entrar("pn-datos")
        datos = {"csrf": csrf, "nombre": "Arepas Doña Rosa", "efectivo": "on", "minutos_expira": "20",
                 "zona_nombre_1": "Centro", "zona_costo_1": "4000", "zona_minimo_1": "12000",
                 "phone_id": "PHONE_ID_DE_DON_MARIO"}  # intento de robarse los mensajes de otro negocio
        for d in range(7):
            datos.update({f"abre_{d}": "17:00", f"cierra_{d}": "01:00"})
        datos["cerrado_0"] = "on"
        self.c.post("/panel/negocio", data=datos)
        n = config.NEGOCIOS["pn-datos"]
        self.assertEqual(n["nombre"], "Arepas Doña Rosa")
        self.assertEqual(n["horario"][4], ("17:00", "01:00"))
        self.assertNotIn(0, n["horario"])
        self.assertEqual(n["zonas"][1]["costo"], 4000)
        self.assertEqual(n["phone_id"], "")  # no cambió

    def test_accion_sobre_pedido_usa_las_reglas_del_dueno(self):
        conversar("pn-cliente", ["hola", "3", "2", "0", "ana", "1", "Calle 10 #5-20", "2", "si"])
        pid = ultimo_pedido("pn-cliente")["id"]
        db.guardar_clave_panel("don-mario", generate_password_hash(CLAVE))
        _, csrf = self.entrar("don-mario")
        with mock.patch("bot.whatsapp.enviar") as enviar:
            self.c.post(f"/panel/pedidos/{pid}/pagado", data={"csrf": csrf})
        self.assertEqual(db.estado_pedido(pid), "APROBADO")
        self.assertIn("pn-cliente", [c.args[1] for c in enviar.call_args_list])  # se avisó al cliente

    def test_cambiar_la_clave_cierra_las_sesiones_abiertas(self):
        negocio_de_prueba("pn-sesion")
        self.entrar("pn-sesion")
        self.assertEqual(self.c.get("/panel/").status_code, 200)
        db.guardar_clave_panel("pn-sesion", generate_password_hash("otra-clave-nueva-123"))  # se fue un empleado
        self.assertEqual(self.c.get("/panel/").status_code, 302)  # su sesión ya no sirve

    def test_numero_de_pedido_gigante_no_rompe_el_panel(self):
        negocio_de_prueba("pn-gigante")
        _, csrf = self.entrar("pn-gigante")
        self.assertEqual(self.c.post("/panel/pedidos/99999999999999/pagado", data={"csrf": csrf}).status_code, 404)

    def test_negocio_inexistente_tambien_compara_la_clave(self):
        with mock.patch("bot.panel.check_password_hash", return_value=False) as comparar:
            self.entrar("negocio-que-no-existe", "lo-que-sea")
        comparar.assert_called_once()  # mismo trabajo (y tiempo) que con un negocio real

    def test_un_negocio_no_ve_pedidos_de_otro(self):
        conversar("pn-ajeno", ["hola", "3", "2", "0", "ana", "1", "Calle 10 #5-20", "2", "si"])
        pid = ultimo_pedido("pn-ajeno")["id"]
        negocio_de_prueba("pn-otro")
        _, csrf = self.entrar("pn-otro")
        self.c.post(f"/panel/pedidos/{pid}/pagado", data={"csrf": csrf})
        self.assertEqual(db.estado_pedido(pid), "PENDIENTE")

    def test_pantalla_en_vivo_pide_entrar(self):
        self.assertEqual(self.c.get("/panel/pedidos/vivo").status_code, 302)

    def test_pantalla_en_vivo_solo_muestra_lo_propio(self):
        conversar("pv-ajeno", ["hola", "3", "2", "0", "ana", "1", "Calle 10 #5-20", "2", "si"])
        negocio_de_prueba("pv-otro")
        self.entrar("pv-otro")
        pagina = self.c.get("/panel/pedidos/vivo").get_data(as_text=True)
        self.assertNotIn("pv-ajeno", pagina)
        self.assertIn("No hay pedidos por atender", pagina)
        self.assertNotIn("<html", pagina)  # solo el pedazo que se reemplaza, no la página entera

    def test_cuando_suena_cada_pedido(self):
        conversar("pv-pago", ["hola", "3", "2", "0", "ana", "1", "Calle 10 #5-20", "2", "si"])  # transferencia
        pedido = ultimo_pedido("pv-pago")
        pid = pedido["id"]
        aviso = f'data-aviso="{pid}:{{}}:{pedido["creado"]}"'
        db.guardar_clave_panel("don-mario", generate_password_hash(CLAVE))
        _, csrf = self.entrar("don-mario")
        vivo = lambda: self.c.get("/panel/pedidos/vivo").get_data(as_text=True)
        self.assertIn(aviso.format("PENDIENTE"), vivo())  # transferencia: suena para que revisen el pago
        with mock.patch("bot.whatsapp.enviar"):
            self.c.post(f"/panel/pedidos/{pid}/pagado", data={"csrf": csrf})
        self.assertIn(aviso.format("APROBADO"), vivo())   # cambia la clave: vuelve a sonar, ya se puede preparar
        with mock.patch("bot.whatsapp.enviar"):
            self.c.post(f"/panel/pedidos/{pid}/salio", data={"csrf": csrf})
        self.assertNotIn(f'data-aviso="{pid}:', vivo())   # ya salió: no hay nada que avisar

    def test_link_sin_pagar_no_suena_pero_se_ve(self):
        conversar("pv-link", ["hola", "3", "2", "0", "ana", "1", "Calle 10 #5-20", "2", "si"])
        pid = ultimo_pedido("pv-link")["id"]
        with db.db() as con:
            con.execute("UPDATE pedidos SET metodo_pago='link' WHERE id=?", (pid,))
        db.guardar_clave_panel("don-mario", generate_password_hash(CLAVE))
        self.entrar("don-mario")
        pagina = self.c.get("/panel/pedidos/vivo").get_data(as_text=True)
        self.assertIn(f'data-pedido="{pid}"', pagina)
        self.assertNotIn(f'data-aviso="{pid}:', pagina)

    def test_botones_sin_recargar_responden_con_el_mensaje(self):
        negocio_de_prueba("pv-boton")
        _, csrf = self.entrar("pv-boton")
        r = self.c.post("/panel/pausa", data={"csrf": csrf}, headers={"X-Panel-Vivo": "1"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("en pausa", r.get_json()["mensaje"])
        self.assertTrue(db.esta_pausado("pv-boton"))
        self.assertEqual(self.c.post("/panel/pausa", data={}, headers={"X-Panel-Vivo": "1"}).status_code, 400)  # CSRF
        self.assertEqual(self.c.post("/panel/pausa", data={"csrf": csrf}).status_code, 302)  # sin JavaScript

    def test_el_script_respeta_la_politica_de_seguridad(self):
        negocio_de_prueba("pv-script")
        self.entrar("pv-script")
        r = self.c.get("/panel/")
        self.assertIn('<script src="/panel/estaticos/pedidos.js">', r.get_data(as_text=True))
        self.assertNotIn("unsafe-inline", r.headers["Content-Security-Policy"].replace("style-src 'self' 'unsafe-inline'", ""))
        js = self.c.get("/panel/estaticos/pedidos.js")
        self.assertEqual(js.status_code, 200)
        self.assertIn("javascript", js.content_type)
        js.close()


class TestHablarConPersona(unittest.TestCase):
    def setUp(self):
        with db.db() as con:
            con.execute("DELETE FROM intentos_panel")
        self.c = crear_app().test_client()

    def entrar(self, negocio_id):
        self.c.get("/panel/entrar")
        with self.c.session_transaction() as s:
            csrf = s["csrf"]
        self.c.post("/panel/entrar", data={"negocio": negocio_id, "clave": CLAVE, "csrf": csrf})
        with self.c.session_transaction() as s:
            return s["csrf"]

    def test_el_pedido_sigue_donde_iba_y_se_avisa_una_sola_vez(self):
        conversar("hp-sigue", ["hola", "1"])
        with mock.patch("bot.notificaciones.persona_pedida") as avisar:
            r = conversar("hp-sigue", ["asesor"])
            conversar("hp-sigue", ["AYUDA!"])  # insiste: no se le repite el aviso al restaurante
        self.assertIn("Ya le avisamos", r)
        self.assertIn("Tu pedido sigue aquí", r)
        avisar.assert_called_once()
        self.assertEqual(db.cargar_sesion("don-mario", "hp-sigue")["estado"], "CANTIDAD")

    def test_el_dueno_recibe_el_telefono_del_cliente(self):
        n = negocio_de_prueba("hp-dueno", con_clave=False)
        negocios.guardar("hp-dueno", {**n, "dueno_telefono": "573009998877"})
        with mock.patch("bot.whatsapp.enviar", return_value=True) as enviar:
            hablar("hp-dueno", "57300111", ["quiero hacer un reclamo"])
        destino, texto = enviar.call_args.args[1:3]
        self.assertEqual(destino, "573009998877")
        self.assertIn("57300111", texto)

    def test_sin_conversacion_no_crea_sesion_ni_saluda(self):
        r = conversar("hp-frase", ["tengo una queja"])
        self.assertIn("Ya le avisamos", r)
        self.assertNotIn("Tu pedido sigue", r)
        self.assertIsNone(db.cargar_sesion("don-mario", "hp-frase"))

    def test_funciona_con_el_negocio_cerrado(self):
        r = conversar("hp-cerrado", ["asesor"], LUNES_3PM)
        self.assertIn("cuando abramos", r)

    def test_una_nota_no_se_confunde_con_pedir_una_persona(self):
        conversar("hp-nota", ["hola", "1", "1", "0", "ana maria", "1", "Calle 10 #5-20", "1", "exacto"])
        r = conversar("hp-nota", ["hablar con el portero"])
        self.assertNotIn("Ya le avisamos", r)
        self.assertEqual(db.cargar_sesion("don-mario", "hp-nota")["notas"], "hablar con el portero")
        self.assertEqual(db.pendientes_persona("hp-nota"), [])

    def test_mensaje_exacto_sirve_aunque_este_en_texto_libre(self):
        conversar("hp-libre", ["hola", "1", "1", "0"])  # le están preguntando el nombre
        self.assertIn("Ya le avisamos", conversar("hp-libre", ["ayuda"]))
        self.assertEqual(db.cargar_sesion("don-mario", "hp-libre")["estado"], "NOMBRE")
        self.assertNotIn("nombre", db.cargar_sesion("don-mario", "hp-libre"))

    def test_frases_con_palabras_debiles_no_avisan(self):
        """Reto 14, parte E: "hablar con" o "agente" dentro de una frase no son pedir un asesor."""
        en_el_menu = {"estado": "CANTIDAD"}
        for frase in ("espera, voy a hablar con mi agente", "voy a hablar con mi esposa",
                      "mi agente de seguros me dijo que pidiera"):
            self.assertFalse(flujo._pide_persona(frase, en_el_menu), frase)
        for frase in ("necesito ayuda con mi pedido", "quiero hablar con una persona",
                      "puedo hablar con alguien?", "agente", "hablar con un asesor", "tengo una queja"):
            self.assertTrue(flujo._pide_persona(frase, en_el_menu), frase)

    def test_da_el_telefono_del_local_solo_si_lo_tiene(self):
        n = negocio_de_prueba("hp-local", con_clave=False)
        self.assertNotIn("llama o escribe", hablar("hp-local", "c-1", ["asesor"]))
        negocios.guardar("hp-local", {**n, "telefono_local": "6015550123"})
        fijo = hablar("hp-local", "c-2", ["asesor"])
        self.assertIn("llama al *6015550123*", fijo)
        self.assertNotIn("wa.me", fijo)  # un fijo no se puede abrir como chat
        negocios.guardar("hp-local", {**n, "telefono_local": "3001234567"})
        self.assertIn("https://wa.me/573001234567", hablar("hp-local", "c-3", ["asesor"]))

    def test_enlace_whatsapp(self):
        from bot.textos import enlace_whatsapp
        self.assertEqual(enlace_whatsapp("3001234567"), "https://wa.me/573001234567")
        self.assertEqual(enlace_whatsapp("573001234567"), "https://wa.me/573001234567")
        self.assertIsNone(enlace_whatsapp("6015550123"))
        self.assertIsNone(enlace_whatsapp(None))

    def test_el_saludo_lo_menciona(self):
        self.assertIn("*asesor*", conversar("hp-saludo", ["hola"]))

    def test_panel_lo_muestra_suena_y_se_marca_atendido(self):
        negocio_de_prueba("hp-panel")
        hablar("hp-panel", "57300222", ["asesor"])
        csrf = self.entrar("hp-panel")
        pagina = self.c.get("/panel/pedidos/vivo").get_data(as_text=True)
        self.assertIn("57300222", pagina)
        self.assertIn('data-aviso="persona:', pagina)
        peticion = db.pendientes_persona("hp-panel")[0]["id"]
        r = self.c.post(f"/panel/personas/{peticion}/atendida", data={"csrf": csrf}, headers={"X-Panel-Vivo": "1"})
        self.assertIn("atendido", r.get_json()["mensaje"])
        self.assertNotIn("57300222", self.c.get("/panel/pedidos/vivo").get_data(as_text=True))
        with mock.patch("bot.notificaciones.persona_pedida") as avisar:
            hablar("hp-panel", "57300222", ["asesor"])  # ya lo atendieron: si vuelve a pedir, es otra petición
        avisar.assert_called_once()

    def test_un_negocio_no_ve_ni_toca_lo_de_otro(self):
        negocio_de_prueba("hp-duena")
        negocio_de_prueba("hp-ajena")
        hablar("hp-duena", "57300333", ["asesor"])
        peticion = db.pendientes_persona("hp-duena")[0]["id"]
        csrf = self.entrar("hp-ajena")
        self.assertNotIn("57300333", self.c.get("/panel/").get_data(as_text=True))
        self.assertEqual(self.c.post(f"/panel/personas/{peticion}/atendida", data={"csrf": csrf}).status_code, 404)
        self.assertEqual(len(db.pendientes_persona("hp-duena")), 1)

    def test_borrar_mis_datos_tambien_lo_borra(self):
        negocio_de_prueba("hp-borra", con_clave=False)
        hablar("hp-borra", "57300444", ["asesor", "borrar mis datos", "BORRAR"])
        self.assertEqual(db.pendientes_persona("hp-borra"), [])

    def test_reiniciar_un_negocio_tambien_lo_borra(self):
        negocio_de_prueba("hp-reinicia", con_clave=False)
        hablar("hp-reinicia", "57300666", ["asesor"])
        db.reiniciar_negocio("hp-reinicia")
        self.assertEqual(db.pendientes_persona("hp-reinicia"), [])

    def test_peticion_vieja_no_se_muestra_y_se_puede_pedir_de_nuevo(self):
        negocio_de_prueba("hp-vieja", con_clave=False)
        hablar("hp-vieja", "57300555", ["asesor"])
        with db.db() as con:
            con.execute("UPDATE pide_persona SET creado=? WHERE negocio_id='hp-vieja'", (db.hace_utc(hours=13),))
        self.assertEqual(db.pendientes_persona("hp-vieja"), [])
        with mock.patch("bot.notificaciones.persona_pedida") as avisar:
            hablar("hp-vieja", "57300555", ["asesor"])
        avisar.assert_called_once()

    def test_telefono_del_local_en_el_panel(self):
        negocio_de_prueba("hp-form")
        csrf = self.entrar("hp-form")
        datos = {"csrf": csrf, "nombre": "Local", "efectivo": "on", "minutos_expira": "20",
                 "zona_nombre_1": "Centro", "zona_costo_1": "4000", "zona_minimo_1": "12000"}
        for d in range(7):
            datos.update({f"abre_{d}": "11:00", f"cierra_{d}": "22:00"})
        self.c.post("/panel/negocio", data={**datos, "telefono_local": "601 555 0123"})
        self.assertEqual(config.NEGOCIOS["hp-form"]["telefono_local"], "6015550123")
        self.c.post("/panel/negocio", data={**datos, "telefono_local": "123"})
        self.assertEqual(config.NEGOCIOS["hp-form"]["telefono_local"], "6015550123")  # inválido: no se guardó


class TestCola(unittest.TestCase):
    def test_un_error_en_la_cola_no_se_propaga(self):
        llamado = []
        cola.encolar("x", lambda: (llamado.append(1), 1 / 0))
        self.assertEqual(llamado, [1])


if __name__ == "__main__":
    unittest.main()
