"""Pruebas de: recoger en el local, y mandar los pedidos pagados a Fudo (con un Fudo FALSO: nunca se llama al real).
Las de Fudo cubren lo que importa en un restaurante con mucho movimiento: que ningún pedido se pierda, que ninguno
llegue dos veces, y que si Fudo falla el dueño se entere."""
import json
import unittest
from unittest import mock

import requests
from werkzeug.security import generate_password_hash

from app import crear_app
from bot import config, db, dueno, flujo, fudo, negocios, pagos
from tests.test_flujo import VIERNES_7PM

CLAVE = "clave-larga-de-prueba-fudo"
LLAVES = {"FX_FUDO_FUDO_KEY": "llave", "FX_FUDO_FUDO_SECRET": "secreto",
          "FX_FUDO_WOMPI_PUBLIC": "pub", "FX_FUDO_WOMPI_INTEGRITY": "integ", "FX_FUDO_WOMPI_EVENTS": "eventos"}


def crear_negocio(negocio_id, **cambios):
    n = negocios.plantilla(f"Prueba {negocio_id}", negocio_id)
    n["dueno_telefono"] = None
    n["menu"] = {
        1: {"nombre": "Hamburguesa", "precio": 20000, "fudo_id": "501",
            "adiciones": [{"nombre": "Tocineta", "precio": 3000}]},
        2: {"nombre": "Gaseosa", "precio": 4000, "fudo_id": "502"},
        3: {"nombre": "Postre sin código", "precio": 9000},
    }
    n["recoger"] = {"activo": True, "direccion": "Calle 85 #12-34", "tiempo": "20 minutos"}
    n.update(cambios)
    negocios.guardar(negocio_id, n)
    return config.NEGOCIOS[negocio_id]


def hablar(negocio_id, telefono, mensajes, ahora=VIERNES_7PM):
    r = None
    for m in mensajes:
        r = flujo.handle_message(negocio_id, telefono, m, ahora)
    return str(r)


def pedido_de(telefono):
    with db.db() as con:
        return con.execute("SELECT * FROM pedidos WHERE telefono=? ORDER BY id DESC LIMIT 1", (telefono,)).fetchone()


# ================================================================ recoger en el local
class TestRecoger(unittest.TestCase):
    def setUp(self):
        self.n = crear_negocio("fx-rec", sellos_meta=1)

    def test_pregunta_primero_y_no_cobra_domicilio(self):
        r = hablar("fx-rec", "rc-1", ["hola"])
        self.assertIn("1. 🛵 *Domicilio*", r)
        self.assertIn("2. 🏃 *Recoger en el local* (Calle 85 #12-34)", r)
        self.assertIn("Lo recoges en el local", hablar("fx-rec", "rc-1", ["2"]))
        r = hablar("fx-rec", "rc-1", ["1", "1", "0", "0", "Ana"])
        self.assertIn("¿Cómo prefieres pagar?", r)  # sin zona ni dirección
        r = hablar("fx-rec", "rc-1", ["1"])     # efectivo: se paga en el local, no se pregunta con cuánto
        self.assertIn("🏃 Lo recoges en: Calle 85 #12-34", r)
        self.assertNotIn("Domicilio (", r)
        self.assertIn("Total: $20.000", r)
        self.assertIn("en efectivo al recogerlo", hablar("fx-rec", "rc-1", ["si"]))
        p = pedido_de("rc-1")
        self.assertEqual((p["recoger"], p["total"], p["zona"]), (1, 20000, "Recoge en el local"))

    def test_domicilio_sigue_igual(self):
        r = hablar("fx-rec", "rc-2", ["hola", "1", "1", "1", "0", "0", "Ana"])
        self.assertIn("¿A qué zona va el domicilio?", r)

    def test_respuesta_rara_vuelve_a_preguntar(self):
        hablar("fx-rec", "rc-3", ["hola"])
        self.assertIn("Escribe *1* para domicilio, *2* para recoger en el local o *3*", hablar("fx-rec", "rc-3", ["7"]))

    def test_listo_para_recoger_avisa_al_cliente(self):
        hablar("fx-rec", "rc-4", ["hola", "2", "1", "1", "0", "0", "Ana", "1", "si"])
        p = pedido_de("rc-4")
        respuesta, avisos = dueno.manejar("fx-rec", self.n, f"listo {p['id']}")
        self.assertIn("listo para recoger", respuesta)
        self.assertIn("Pasa por él a Calle 85 #12-34", avisos[0][1])
        self.assertIn("Listo para recoger", hablar("fx-rec", "rc-4", ["estado"]))

    def test_los_sellos_se_guardan_para_un_domicilio(self):
        with db.db() as con:
            db._sumar_sellos(con, "fx-rec", db.cliente_huella("fx-rec", "rc-5"), 1)
        r = hablar("fx-rec", "rc-5", ["hola", "2", "1", "1", "0", "0", "Ana"])
        self.assertNotIn("GRATIS", r)
        hablar("fx-rec", "rc-5", ["1", "si"])
        self.assertEqual(pedido_de("rc-5")["premio_sellos"], 0)
        self.assertEqual(db.sellos("fx-rec", "rc-5"), 1)  # siguen ahí

    def test_si_el_dueno_apaga_recoger_a_mitad_pasa_a_domicilio(self):
        hablar("fx-rec", "rc-6", ["hola", "2", "1", "1", "0", "0", "Ana", "1"])
        negocios.guardar("fx-rec", {**self.n, "recoger": {"activo": False}})
        self.assertIn("te lo llevamos", hablar("fx-rec", "rc-6", ["si"]))
        self.assertIsNone(pedido_de("rc-6"))

    def test_repetir_recuerda_que_lo_recogio(self):
        hablar("fx-rec", "rc-7", ["hola", "2", "1", "1", "0", "0", "Ana", "1", "si"])
        dueno.manejar("fx-rec", self.n, f"entregado {pedido_de('rc-7')['id']}")
        r = hablar("fx-rec", "rc-7", ["hola", "repetir"])
        self.assertIn("Lo recoges en el local", r)
        self.assertIn("¿Cómo prefieres pagar?", r)

    def test_sin_recoger_activo_no_pregunta(self):
        crear_negocio("fx-rec2", recoger={"activo": False})
        self.assertNotIn("Recoger en el local", hablar("fx-rec2", "rc-8", ["hola"]))


# ================================================================ Fudo (falso)
class Respuesta:
    def __init__(self, codigo, cuerpo=None, cabeceras=None):
        self.status_code = codigo
        self._cuerpo = cuerpo
        self.headers = cabeceras or {}
        self.content = json.dumps(cuerpo).encode() if cuerpo is not None else b""

    def json(self):
        if self._cuerpo is None:
            raise ValueError("sin cuerpo")
        return self._cuerpo


class FudoFalso:
    """Imita a Fudo. "respuestas" es la lista de lo que contestará a cada creación de venta (o una excepción)."""
    def __init__(self, respuestas=None):
        self.respuestas = list(respuestas or [])
        self.tokens = 0
        self.ventas = []          # cuerpos recibidos para crear ventas
        self.siguiente = 9000

    def post(self, url, json=None, **kwargs):  # el token
        self.tokens += 1
        return Respuesta(200, {"token": f"token-{self.tokens}", "exp": "9999999999"})

    def request(self, metodo, url, data=None, headers=None, **kwargs):
        self.ventas.append({"metodo": metodo, "url": url, "cuerpo": json.loads(data) if data else None,
                            "headers": headers})
        respuesta = self.respuestas.pop(0) if self.respuestas else "ok"
        if isinstance(respuesta, Exception):
            raise respuesta
        if respuesta == "ok":
            self.siguiente += 1
            return Respuesta(200, {"atomic:results": [{"data": {"type": "Sale", "id": str(self.siguiente)}}]})
        return respuesta


class BaseFudo(unittest.TestCase):
    def setUp(self):
        self.entorno = mock.patch.dict("os.environ", LLAVES)
        self.entorno.start()
        self.n = crear_negocio("fx-fudo", fudo={"activo": True, "producto_domicilio": "999"},
                               pagos={"efectivo": True, "transferencia": "Nequi 300", "link": {"minutos_expira": 30}})
        negocios.cargar()  # para que lea las llaves de Wompi del entorno
        self.n = config.NEGOCIOS["fx-fudo"]
        fudo._tokens.clear()
        with db.db() as con:
            for tabla in ("pedidos", "sesiones", "fudo_envios"):
                con.execute(f"DELETE FROM {tabla} WHERE negocio_id='fx-fudo'")
        self.falso = FudoFalso()
        self.parches = [mock.patch.object(fudo.requests, "post", self.falso.post),
                        mock.patch.object(fudo.requests, "request", self.falso.request),
                        mock.patch("bot.notificaciones.fudo_fallo")]
        for p in self.parches:
            p.start()
        self.aviso = self.parches[2].new if hasattr(self.parches[2], "new") else None

    def tearDown(self):
        mock.patch.stopall()

    def envio(self, pedido):
        return db.envio_fudo("fx-fudo", pedido["id"])

    def pedido_transferencia(self, telefono, extra=()):
        """Un pedido a domicilio por transferencia (hamburguesa con tocineta), todavía sin pagar."""
        hablar("fx-fudo", telefono, ["hola", "1", "1", "1", "1", "0", "Ana Pérez", "1", "Calle 10 #5-20", "2",
                                     *extra, "si"])
        return pedido_de(telefono)

    def pagar_a_mano(self, pedido):
        return dueno.manejar("fx-fudo", self.n, f"pagado {pedido['id']}")


class TestFudoEnvio(BaseFudo):
    def test_pagado_llega_a_fudo_con_todo(self):
        p = self.pedido_transferencia("fu-1", ["sin cebolla por favor"])
        self.assertEqual(self.falso.ventas, [])           # sin pagar: todavía no va a Fudo
        self.pagar_a_mano(p)
        self.assertEqual(len(self.falso.ventas), 1)
        envio = self.envio(p)
        self.assertEqual((envio["estado"], envio["venta_fudo"]), ("ENVIADO", "9001"))
        llamada = self.falso.ventas[0]
        self.assertTrue(llamada["url"].endswith("/operations"))
        self.assertIn("ext=", llamada["headers"]["Content-Type"])
        self.assertEqual(llamada["headers"]["Authorization"], "Bearer token-1")
        ops = llamada["cuerpo"]["atomic:operations"]
        venta = ops[0]["data"]
        self.assertEqual((venta["type"], venta["attributes"]["saleType"], venta["attributes"]["customerName"]),
                         ("Sale", "TAKEAWAY", "Ana Pérez"))
        self.assertIn(f"WhatsApp #{p['id']}", venta["attributes"]["comment"])
        self.assertIn("Calle 10 #5-20", venta["attributes"]["comment"])
        self.assertIn("sin cebolla", venta["attributes"]["comment"])
        self.assertLessEqual(len(venta["attributes"]["comment"]), fudo.MAX_COMENTARIO)
        hamburguesa, domicilio = ops[1]["data"], ops[2]["data"]
        self.assertEqual(hamburguesa["relationships"]["product"]["data"]["id"], "501")
        self.assertEqual(hamburguesa["attributes"]["price"], 23000)          # con la tocineta
        self.assertEqual(hamburguesa["attributes"]["comment"], "+ Tocineta")
        self.assertEqual(hamburguesa["relationships"]["sale"]["data"], {"type": "Sale", "lid": "1"})
        self.assertEqual(venta["lid"], "1")
        import uuid as uuid_mod
        self.assertEqual(uuid_mod.UUID(hamburguesa["attributes"]["uuid"]).version, 4)  # el formato que pide Fudo
        self.assertEqual((domicilio["relationships"]["product"]["data"]["id"], domicilio["attributes"]["price"]),
                         ("999", 3000))

    def test_nunca_dos_veces_el_mismo_pedido(self):
        p = self.pedido_transferencia("fu-2")
        self.pagar_a_mano(p)
        fudo.programar_envio("fx-fudo", p["id"])  # p. ej. un aviso repetido
        fudo.procesar_pendientes("fx-fudo")
        fudo.revisar_bandeja()
        self.assertEqual(len(self.falso.ventas), 1)

    def test_el_token_se_reusa(self):
        for tel in ("fu-3a", "fu-3b"):
            self.pagar_a_mano(self.pedido_transferencia(tel))
        self.assertEqual((self.falso.tokens, len(self.falso.ventas)), (1, 2))

    def test_token_vencido_se_renueva_una_vez(self):
        self.falso.respuestas = [Respuesta(401, {"errors": [{"title": "Unauthorized"}]}), "ok"]
        p = self.pedido_transferencia("fu-4")
        self.pagar_a_mano(p)
        self.assertEqual(self.falso.tokens, 2)
        self.assertEqual(self.envio(p)["estado"], "ENVIADO")
        # el reintento va con las MISMAS cabeceras (antes se perdía el Content-Type del envío)
        self.assertEqual(self.falso.ventas[1]["headers"]["Content-Type"], fudo.TIPO_ATOMICO)
        self.assertEqual(self.falso.ventas[1]["headers"]["Authorization"], "Bearer token-2")

    def test_wompi_aprobado_va_solo_a_fudo_y_tardio_no(self):
        hablar("fx-fudo", "fu-5", ["hola", "1", "2", "4", "0", "Ana", "1", "Calle 10 #5-20", "3", "si"])
        p = pedido_de("fu-5")
        evento = pagos.armar_evento(p["referencia"], "APPROVED", p["total"] * 100, "eventos", "tx-fu-5", 1)
        pagos.procesar_evento_pago("fx-fudo", evento)
        self.assertEqual(self.envio(p)["estado"], "ENVIADO")
        hablar("fx-fudo", "fu-6", ["hola", "1", "2", "4", "0", "Ana", "1", "Calle 10 #5-20", "3", "si"])
        tarde = pedido_de("fu-6")
        with db.db() as con:
            con.execute("UPDATE pedidos SET estado_pago='EXPIRADO' WHERE id=?", (tarde["id"],))
        evento = pagos.armar_evento(tarde["referencia"], "APPROVED", tarde["total"] * 100, "eventos", "tx-fu-6", 1)
        pagos.procesar_evento_pago("fx-fudo", evento)
        self.assertIsNone(self.envio(tarde))  # pagó tarde: primero se confirma con el cliente

    def test_efectivo_solo_si_el_dueno_lo_activa(self):
        hablar("fx-fudo", "fu-7", ["hola", "1", "2", "4", "0", "Ana", "1", "Calle 10 #5-20", "1", "exacto", "si"])
        self.assertIsNone(self.envio(pedido_de("fu-7")))
        negocios.guardar("fx-fudo", {**self.n, "fudo": {**self.n["fudo"], "enviar_efectivo": True}})
        hablar("fx-fudo", "fu-8", ["hola", "1", "2", "4", "0", "Ana", "1", "Calle 10 #5-20", "1", "exacto", "si"])
        self.assertEqual(self.envio(pedido_de("fu-8"))["estado"], "ENVIADO")
        self.assertIn("COBRAR AL ENTREGAR", self.falso.ventas[-1]["cuerpo"]["atomic:operations"][0]["data"]
                      ["attributes"]["comment"])

    def test_recoger_va_sin_domicilio(self):
        hablar("fx-fudo", "fu-9", ["hola", "2", "2", "1", "0", "Ana", "2", "si"])
        p = pedido_de("fu-9")
        self.pagar_a_mano(p)
        ops = self.falso.ventas[0]["cuerpo"]["atomic:operations"]
        self.assertEqual(len(ops), 2)  # la venta y la gaseosa, sin domicilio
        self.assertIn("RECOGE EN EL LOCAL", ops[0]["data"]["attributes"]["comment"])

    def test_sin_llaves_o_apagado_no_manda_nada(self):
        with mock.patch.dict("os.environ", {"FX_FUDO_FUDO_KEY": ""}):
            self.pagar_a_mano(self.pedido_transferencia("fu-10"))
        negocios.guardar("fx-fudo", {**self.n, "fudo": {"activo": False}})
        self.pagar_a_mano(self.pedido_transferencia("fu-11"))
        self.assertEqual(self.falso.ventas, [])


class TestFudoFallas(BaseFudo):
    def vencer_espera(self, pedido):
        with db.db() as con:
            con.execute("UPDATE fudo_envios SET proximo=? WHERE pedido_id=?", (db.hace_utc(seconds=1), pedido["id"]))

    def test_fudo_saturado_espera_lo_que_pide_y_reintenta(self):
        self.falso.respuestas = [Respuesta(429, cabeceras={"Retry-After": "120"}), "ok"]
        p = self.pedido_transferencia("ff-1")
        self.pagar_a_mano(p)
        envio = self.envio(p)
        self.assertEqual(envio["estado"], "PENDIENTE")
        self.assertGreater(envio["proximo"], db.hace_utc(seconds=-100))  # esperará ~120 s
        fudo.revisar_bandeja()
        self.assertEqual(len(self.falso.ventas), 1)  # todavía no toca
        self.vencer_espera(p)
        fudo.revisar_bandeja()
        self.assertEqual(self.envio(p)["estado"], "ENVIADO")

    def test_espera_exagerada_tiene_tope(self):
        self.falso.respuestas = [Respuesta(429, cabeceras={"Retry-After": "999999"})]
        p = self.pedido_transferencia("ff-1b")
        self.pagar_a_mano(p)
        self.assertLessEqual(self.envio(p)["proximo"], db.hace_utc(seconds=-fudo.ESPERA_MAXIMA - 5))

    def test_mismo_pedido_mismos_uuid(self):
        self.assertEqual(fudo.uuid_fijo("n", 1, 0), fudo.uuid_fijo("n", 1, 0))
        self.assertNotEqual(fudo.uuid_fijo("n", 1, 0), fudo.uuid_fijo("n", 2, 0))

    def test_domicilio_gratis_por_sellos_no_se_cobra_en_fudo(self):
        with db.db() as con:
            db._sumar_sellos(con, "fx-fudo", db.cliente_huella("fx-fudo", "ff-1c"), 1)
        negocios.guardar("fx-fudo", {**self.n, "sellos_meta": 1})
        p = self.pedido_transferencia("ff-1c")
        self.assertEqual(p["premio_sellos"], 1)
        self.pagar_a_mano(p)
        ops = self.falso.ventas[0]["cuerpo"]["atomic:operations"]
        self.assertEqual(len(ops), 2)  # venta + hamburguesa, sin el domicilio
        self.assertIn("domicilio gratis por sellos", ops[0]["data"]["attributes"]["comment"])

    def test_nunca_por_http_sin_cifrar(self):
        with mock.patch.object(fudo, "URL_API", "http://api.fu.do/v1alpha1"):
            p = self.pedido_transferencia("ff-1d")
            self.pagar_a_mano(p)
        self.assertEqual(self.falso.ventas, [])
        self.assertEqual(self.envio(p)["estado"], "ERROR")

    def test_fudo_caido_reintenta_y_al_final_avisa(self):
        self.falso.respuestas = [Respuesta(503)] * (fudo.MAX_INTENTOS + 2)
        p = self.pedido_transferencia("ff-2")
        self.pagar_a_mano(p)
        for _ in range(fudo.MAX_INTENTOS + 2):
            self.vencer_espera(p)
            fudo.revisar_bandeja()
        self.assertEqual(len(self.falso.ventas), fudo.MAX_INTENTOS)
        self.assertEqual(self.envio(p)["estado"], "ERROR")
        from bot import notificaciones
        notificaciones.fudo_fallo.assert_called_once()

    def test_conexion_cortada_al_crear_no_se_reintenta_sola(self):
        """Lo más delicado: si se corta DESPUÉS de mandar, la venta pudo quedar creada. Reintentar solo la
        duplicaría en la caja; queda DUDOSO y el dueño decide."""
        self.falso.respuestas = [requests.ReadTimeout("sin respuesta"), "ok"]
        p = self.pedido_transferencia("ff-3")
        self.pagar_a_mano(p)
        self.assertEqual(self.envio(p)["estado"], "DUDOSO")
        self.vencer_espera(p)
        fudo.revisar_bandeja()
        self.assertEqual(len(self.falso.ventas), 1)  # no lo volvió a mandar
        self.assertTrue(db.decidir_envio_fudo("fx-fudo", p["id"], "reenviar"))  # el dueño revisó: no estaba
        fudo.procesar_pendientes("fx-fudo")
        self.assertEqual(self.envio(p)["estado"], "ENVIADO")

    def test_sin_conectar_si_se_reintenta(self):
        self.falso.respuestas = [requests.ConnectTimeout("no conecta"), "ok"]
        p = self.pedido_transferencia("ff-4")
        self.pagar_a_mano(p)
        self.assertEqual(self.envio(p)["estado"], "PENDIENTE")  # nunca llegó a Fudo: seguro reintentar

    def test_producto_sin_codigo_no_se_manda_y_avisa(self):
        hablar("fx-fudo", "ff-5", ["hola", "1", "3", "2", "0", "Ana", "1", "Calle 10 #5-20", "2", "si"])
        p = pedido_de("ff-5")
        self.pagar_a_mano(p)
        envio = self.envio(p)
        self.assertEqual(envio["estado"], "ERROR")
        self.assertIn("Postre sin código", envio["error"])
        self.assertEqual(self.falso.ventas, [])  # ni lo intentó

    def test_error_de_fudo_se_guarda_corto_y_sin_datos_del_cliente(self):
        self.falso.respuestas = [Respuesta(422, {"errors": [{"detail": "El producto no existe " + "x" * 500}]})]
        p = self.pedido_transferencia("ff-6")
        self.pagar_a_mano(p)
        envio = self.envio(p)
        self.assertEqual(envio["estado"], "ERROR")
        self.assertLessEqual(len(envio["error"]), 300)
        self.assertNotIn("ff-6", envio["error"])

    def test_envio_trabado_pasa_a_dudoso(self):
        p = self.pedido_transferencia("ff-7")
        db.encolar_fudo("fx-fudo", p["id"])
        with db.db() as con:
            con.execute("UPDATE fudo_envios SET estado='ENVIANDO', actualizado=? WHERE pedido_id=?",
                        (db.hace_utc(minutes=10), p["id"]))
        fudo.revisar_bandeja()
        self.assertEqual(self.envio(p)["estado"], "DUDOSO")

    def test_cancelado_antes_de_salir_no_se_manda(self):
        p = self.pedido_transferencia("ff-8")
        db.encolar_fudo("fx-fudo", p["id"])
        dueno.manejar("fx-fudo", self.n, f"cancelar {p['id']}")
        fudo.procesar_pendientes("fx-fudo")
        self.assertEqual(self.falso.ventas, [])


class TestFudoPanel(BaseFudo):
    def entrar(self):
        db.guardar_clave_panel("fx-fudo", generate_password_hash(CLAVE))
        with db.db() as con:
            con.execute("DELETE FROM intentos_panel")
        c = crear_app().test_client()
        c.get("/panel/entrar")
        with c.session_transaction() as s:
            csrf = s["csrf"]
        c.post("/panel/entrar", data={"negocio": "fx-fudo", "clave": CLAVE, "csrf": csrf})
        with c.session_transaction() as s:
            return c, s["csrf"]

    def test_reenviar_y_no_tocar_pedidos_de_otro_restaurante(self):
        self.falso.respuestas = [requests.ReadTimeout("x"), "ok"]
        p = self.pedido_transferencia("fp-1")
        self.pagar_a_mano(p)
        c, csrf = self.entrar()
        self.assertIn("Revisa si está en Fudo", c.get("/panel/").get_data(as_text=True))
        r = c.post(f"/panel/pedidos/{p['id']}/fudo/reenviar", data={"csrf": csrf}, follow_redirects=True)
        self.assertIn("Reenviando", r.get_data(as_text=True))
        self.assertEqual(self.envio(p)["estado"], "ENVIADO")
        crear_negocio("fx-otro")
        hablar("fx-otro", "fp-2", ["hola", "1", "2", "4", "0", "Ana", "1", "Calle 10 #5-20", "1", "exacto", "si"])
        ajeno = pedido_de("fp-2")
        self.assertEqual(c.post(f"/panel/pedidos/{ajeno['id']}/fudo/enviar", data={"csrf": csrf}).status_code, 404)
        self.assertEqual(c.post(f"/panel/pedidos/{p['id']}/fudo/borrar", data={"csrf": csrf}).status_code, 404)

    def test_codigo_fudo_solo_numeros_y_llaves_nunca_en_el_panel(self):
        c, csrf = self.entrar()
        datos = {"csrf": csrf, "nombre_1": "Hamburguesa", "precio_1": "20000", "fudo_1": "abc'; DROP",
                 "nombre_2": "Gaseosa", "precio_2": "4000", "nombre_3": "Postre", "precio_3": "9000"}
        r = c.post("/panel/menu", data=datos, follow_redirects=True)
        self.assertIn("código de Fudo", r.get_data(as_text=True))
        self.assertEqual(config.NEGOCIOS["fx-fudo"]["menu"][1]["fudo_id"], "501")  # no cambió
        pagina = c.get("/panel/negocio").get_data(as_text=True)
        self.assertNotIn("secreto", pagina)  # el valor de la llave nunca se muestra
        self.assertIn("llaves de Fudo están puestas", pagina)
        self.assertNotIn("secreto", negocios.a_json(config.NEGOCIOS["fx-fudo"]))  # ni se guarda en la base


if __name__ == "__main__":
    unittest.main()
