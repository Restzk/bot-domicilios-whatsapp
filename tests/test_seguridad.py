"""Pruebas de la revisión de seguridad: PIN del dueño, llaves débiles, sesiones, mensajes viejos y enlaces."""
import time
import unittest
from unittest import mock

from werkzeug.security import generate_password_hash

import app as servidor
from app import crear_app
from bot import config, db, flujo
from tests.test_app import firmado, mensaje_de_meta
from tests.test_flujo import conversar
from tests.test_negocios_panel import CLAVE, negocio_de_prueba

DUENO = "573000000001"
PIN = "482915"


def del_dueno(texto, **extra):
    data = mensaje_de_meta("text", text={"body": texto}, **extra)
    data["entry"][0]["changes"][0]["value"]["messages"][0]["from"] = DUENO
    return firmado(data)


class TestPinDelDueno(unittest.TestCase):
    def setUp(self):
        self.c = crear_app().test_client()
        with db.db() as con:
            con.execute("DELETE FROM intentos_panel WHERE clave='pin:don-mario'")
        db.guardar_pin_dueno("don-mario", generate_password_hash(PIN))  # también lo deja bloqueado
        db.pausar("don-mario", False)

    def escribir(self, texto):
        with mock.patch("bot.whatsapp.enviar") as enviar:
            self.c.post("/webhook", **del_dueno(texto))
        return [c.args[2] for c in enviar.call_args_list if c.args[1] == DUENO][-1]

    def test_sin_pin_los_comandos_no_se_ejecutan(self):
        self.assertIn("primero escribe *pin*", self.escribir("pausa"))
        self.assertFalse(db.esta_pausado("don-mario"))  # ni siquiera se intentó

    def test_es_comando_reconoce_lo_mismo_que_manejar(self):
        from bot import dueno
        for texto in ("pedidos", "Salió 12", "resumen semana", "devuelto #3", "MENÚ"):
            self.assertTrue(dueno.es_comando(texto), texto)
        for texto in ("hola", "1", "pin 482915", "salio"):
            self.assertFalse(dueno.es_comando(texto), texto)

    def test_con_el_pin_funcionan_y_bloquear_los_cierra(self):
        self.assertIn("activos 12 horas", self.escribir(f"pin {PIN}"))
        self.assertIn("Comandos del dueño", self.escribir("ayuda"))
        self.escribir("bloquear")
        self.assertIn("primero escribe *pin*", self.escribir("ayuda"))

    def test_pin_equivocado_y_bloqueo_por_intentos(self):
        self.assertIn("incorrecto", self.escribir("pin 000000"))
        for _ in range(4):
            self.escribir("pin 000000")
        self.assertIn("Demasiados intentos", self.escribir(f"pin {PIN}"))  # ni con el bueno
        self.assertFalse(db.dueno_desbloqueado("don-mario"))

    def test_el_acceso_vence(self):
        self.escribir(f"pin {PIN}")
        with db.db() as con:
            con.execute("UPDATE pin_dueno SET desbloqueado_hasta=? WHERE negocio_id='don-mario'",
                        (db.hace_utc(minutes=1),))
        self.assertIn("primero escribe *pin*", self.escribir("ayuda"))

    def test_negocio_sin_pin_dice_como_crearlo(self):
        with db.db() as con:
            con.execute("DELETE FROM pin_dueno WHERE negocio_id='don-mario'")
        self.assertIn("python admin.py pin don-mario", self.escribir("pedidos"))

    def test_un_mensaje_normal_del_dueno_sigue_siendo_de_cliente(self):
        # Abierto a la fuerza: el negocio de prueba cierra los lunes y la prueba no debe depender del día
        with mock.patch("bot.horario.esta_abierto", return_value=True):
            self.assertIn("Bienvenido", self.escribir("hola"))  # así puede probar su propio bot

    def test_cambiar_el_whatsapp_del_dueno_en_el_panel_cierra_los_comandos(self):
        negocio_de_prueba("s-cambia-tel")
        db.guardar_pin_dueno("s-cambia-tel", generate_password_hash(PIN))
        db.desbloquear_dueno("s-cambia-tel", 1)
        c = crear_app().test_client()
        c.get("/panel/entrar")
        with c.session_transaction() as s:
            csrf = s["csrf"]
        c.post("/panel/entrar", data={"negocio": "s-cambia-tel", "clave": CLAVE, "csrf": csrf})
        with c.session_transaction() as s:
            csrf = s["csrf"]
        datos = {"csrf": csrf, "nombre": "Local", "efectivo": "on", "minutos_expira": "20",
                 "zona_nombre_1": "Centro", "zona_costo_1": "3000", "zona_minimo_1": "15000",
                 "dueno_telefono": "573112223344"}
        for d in range(7):
            datos.update({f"abre_{d}": "11:00", f"cierra_{d}": "22:00"})
        c.post("/panel/negocio", data=datos)
        self.assertEqual(config.NEGOCIOS["s-cambia-tel"]["dueno_telefono"], "573112223344")
        self.assertFalse(db.dueno_desbloqueado("s-cambia-tel"))


class TestLlavesDebiles(unittest.TestCase):
    def test_verify_token_debil_no_verifica_el_webhook(self):
        with mock.patch.dict("os.environ", {"VERIFY_TOKEN": "pon-aqui-un-texto-largo-y-aleatorio"}):
            c = crear_app().test_client()
        url = "/webhook?hub.mode=subscribe&hub.verify_token=pon-aqui-un-texto-largo-y-aleatorio&hub.challenge=x"
        self.assertEqual(c.get(url).status_code, 403)

    def test_panel_secret_key_debil_apaga_el_panel(self):
        with mock.patch.dict("os.environ", {"PANEL_SECRET_KEY": "corta"}):
            c = crear_app().test_client()
        self.assertEqual(c.get("/panel/entrar").status_code, 503)
        crear_app()  # deja el panel como estaba para las demás pruebas

    def test_que_cuenta_como_debil(self):
        self.assertTrue(config.secreto_debil(None))
        self.assertTrue(config.secreto_debil("x" * 31))
        self.assertTrue(config.secreto_debil("pon-aqui-otro-texto-largo-y-aleatorio-123"))
        self.assertFalse(config.secreto_debil("k3Jd9-aQ_2mZp8vX0rT5yW1nB6cH4fL7eS"))


class TestSesionDelPanel(unittest.TestCase):
    def test_la_sesion_se_cierra_al_pasar_el_maximo(self):
        negocio_de_prueba("s-sesion")
        c = crear_app().test_client()
        c.get("/panel/entrar")
        with c.session_transaction() as s:
            csrf = s["csrf"]
        c.post("/panel/entrar", data={"negocio": "s-sesion", "clave": CLAVE, "csrf": csrf})
        self.assertEqual(c.get("/panel/").status_code, 200)
        with c.session_transaction() as s:
            s["inicio"] = time.time() - 17 * 3600  # entró hace 17 horas
        self.assertEqual(c.get("/panel/pedidos/vivo").status_code, 302)  # aunque la pantalla siga pidiendo


class TestMensajesViejos(unittest.TestCase):
    def test_un_aviso_de_hace_mas_de_dos_dias_se_ignora(self):
        viejo = str(int(time.time()) - 3 * 24 * 3600)
        data = mensaje_de_meta("text", text={"body": "hola"}, timestamp=viejo)
        with mock.patch("bot.whatsapp.enviar") as enviar:
            crear_app().test_client().post("/webhook", **firmado(data))
        enviar.assert_not_called()

    def test_uno_reciente_si_se_responde(self):
        self.assertFalse(servidor.mensaje_viejo({"timestamp": str(int(time.time()) - 60)}))
        self.assertTrue(servidor.mensaje_viejo({"timestamp": "no-es-un-numero"}))


class TestEnlaces(unittest.TestCase):
    def test_no_se_aceptan_enlaces_en_nombre_direccion_ni_notas(self):
        self.assertIn("no aceptamos enlaces", conversar("s-link-1", ["hola", "1", "1", "0", "www.premio.co"]))
        r = conversar("s-link-2", ["hola", "1", "1", "0", "ana", "1", "entra a bit.ly/x calle 10"])
        self.assertIn("no aceptamos enlaces", r)
        conversar("s-link-3", ["hola", "1", "2", "0", "ana", "1", "Calle 10 #5-20", "1", "exacto"])
        self.assertIn("no aceptamos enlaces", conversar("s-link-3", ["https://premio.com reclama"]))
        self.assertNotIn("notas", db.cargar_sesion("don-mario", "s-link-3"))

    def test_direcciones_normales_si_pasan(self):
        for direccion in ("Calle 10 #5-20 apto 301", "Cra. 7 No. 45.12, torre B", "Av. Boyacá 12-30",
                          "Av.El Dorado 68-20", "Urb.La Floresta casa 3", "Apto.301", "Cra.15 #4-20", "Mz.B casa 4",
                          "Calle 5 sur No.42", "Cl.De la Paz", "sin cebolla.es para mi hijo", "Ma.José", "Sta.Fe"):
            self.assertIsNone(flujo.ENLACE.search(direccion), direccion)

    def test_enlaces_disfrazados_tambien_se_bloquean(self):
        # Encontrados probando el bot como atacante: antes se colaban porque a la terminación le seguía un punto,
        # una coma o un paréntesis, o porque era de otro país
        for trampa in ("nequi.com.shop.mx", "nequi.com.ar", "NEQUI.COM.AR", "pagos-nequi.mx", "nequi.pe/pago",
                       "Entra a nequi.com, ya", "nequi.com.", "(nequi.co)", "premio.lat", "gana.vip/x"):
            self.assertIsNotNone(flujo.ENLACE.search(trampa), trampa)

    def test_la_ubicacion_con_enlace_en_el_nombre_lo_descarta(self):
        conversar("s-link-4", ["hola", "1", "2", "0", "ana", "1"])
        r = flujo.recibir_ubicacion("don-mario", "s-link-4", 4.65, -74.08, "Gana premios en premio.com/x")
        self.assertIn("escribe la dirección", r)
        self.assertNotIn("direccion", db.cargar_sesion("don-mario", "s-link-4"))


if __name__ == "__main__":
    unittest.main()
