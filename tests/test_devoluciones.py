"""Pruebas de: plata por devolver, pago tardío, datos personales fuera de los registros y tiempo de entrega."""
import contextlib
import io
import unittest
from unittest import mock

from werkzeug.security import generate_password_hash

from app import crear_app
from bot import config, db, dueno, negocios, pagos, textos
from tests.test_flujo import conversar, ultimo_pedido
from tests.test_pagos import evento, pedir_con_link

CLAVE = "clave-larga-de-prueba"
NEGOCIO = config.NEGOCIOS["don-mario"]


def comando(texto):
    return dueno.manejar("don-mario", NEGOCIO, texto)


def devolver():
    return [p["id"] for p in db.pedidos_por_devolver("don-mario")]


def pago_con_otro_valor(telefono):
    _, ref, pid = pedir_con_link(telefono)
    with mock.patch("bot.whatsapp.enviar"):
        pagos.procesar_evento_pago("don-mario", evento(ref, "APPROVED", 100000, tx_id=f"tx-{telefono}"))
    return pid


class TestPlataPorDevolver(unittest.TestCase):
    def test_rechazar_un_pago_con_otro_valor_promete_devolverlo(self):
        pid = pago_con_otro_valor("v-rechaza")
        respuesta, avisos = comando(f"rechazar {pid}")
        self.assertIn("Revisa en tu panel de Wompi", respuesta)
        self.assertIn("Te devolveremos", avisos[0][1])
        self.assertNotIn("No pudimos confirmar", avisos[0][1])  # la plata sí llegó
        self.assertIn(pid, devolver())

    def test_cancelar_un_pago_con_otro_valor_promete_devolverlo(self):
        pid = pago_con_otro_valor("v-cancela")
        respuesta, avisos = comando(f"cancelar {pid}")
        self.assertIn("devuélvele el dinero", respuesta)
        self.assertIn("Te devolveremos", avisos[0][1])
        self.assertIn(pid, devolver())

    def test_cancelar_un_pedido_pagado_queda_por_devolver_hasta_marcarlo(self):
        _, ref, pid = pedir_con_link("v-pagado")
        with mock.patch("bot.whatsapp.enviar"):
            pagos.procesar_evento_pago("don-mario", evento(ref, "APPROVED", 5900000, tx_id="tx-v-pagado"))
        self.assertIn("ya estaba PAGADO", comando(f"cancelar {pid}")[0])
        self.assertIn(f"#{pid}", comando("pedidos")[0])  # también se ve por WhatsApp
        self.assertIn("anoté", comando(f"devuelto {pid}")[0])
        self.assertNotIn(pid, devolver())
        self.assertIn("no tiene plata", comando(f"devuelto {pid}")[0])

    def test_rechazar_una_transferencia_sin_pago_no_pide_devolver(self):
        conversar("v-transf", ["hola", "3", "2", "0", "ana", "1", "Calle 10 #5-20", "2", "si"])
        pid = ultimo_pedido("v-transf")["id"]
        comando(f"rechazar {pid}")
        self.assertNotIn(pid, devolver())

    def test_pago_tardio_de_un_pedido_cancelado_queda_por_devolver(self):
        _, ref, pid = pedir_con_link("v-tarde")
        comando(f"cancelar {pid}")
        with mock.patch("bot.whatsapp.enviar"):
            _, res = pagos.procesar_evento_pago("don-mario", evento(ref, "APPROVED", 5900000, tx_id="tx-v-tarde"))
        self.assertTrue(res["tardio"])
        self.assertIn(pid, devolver())

    def test_no_se_borran_los_datos_mientras_haya_plata_por_devolver(self):
        pid = pago_con_otro_valor("v-datos")
        comando(f"cancelar {pid}")
        self.assertTrue(db.tiene_pedido_activo("don-mario", "v-datos"))
        comando(f"devuelto {pid}")
        self.assertFalse(db.tiene_pedido_activo("don-mario", "v-datos"))

    def test_un_dueno_no_puede_marcar_lo_de_otro_negocio(self):
        pid = pago_con_otro_valor("v-ajeno")
        comando(f"cancelar {pid}")
        self.assertFalse(db.marcar_por_devolver("otro-negocio", pid, False))
        self.assertIn(pid, devolver())


class TestEnElPanel(unittest.TestCase):
    def setUp(self):
        with db.db() as con:
            con.execute("DELETE FROM intentos_panel")
        db.guardar_clave_panel("don-mario", generate_password_hash(CLAVE))
        self.c = crear_app().test_client()
        self.c.get("/panel/entrar")
        with self.c.session_transaction() as s:
            csrf = s["csrf"]
        self.c.post("/panel/entrar", data={"negocio": "don-mario", "clave": CLAVE, "csrf": csrf})
        with self.c.session_transaction() as s:
            self.csrf = s["csrf"]

    def vivo(self):
        return self.c.get("/panel/pedidos/vivo").get_data(as_text=True)

    def test_la_plata_por_devolver_suena_y_se_marca_desde_el_panel(self):
        pid = pago_con_otro_valor("p-devolver")
        comando(f"cancelar {pid}")
        self.assertIn(f'data-aviso="devolver:{pid}:', self.vivo())
        self.assertIn("revisa en Wompi", self.vivo())
        r = self.c.post(f"/panel/pedidos/{pid}/devuelto", data={"csrf": self.csrf}, headers={"X-Panel-Vivo": "1"})
        self.assertIn("anoté", r.get_json()["mensaje"])
        self.assertNotIn(f'data-aviso="devolver:{pid}:', self.vivo())

    def test_pago_tardio_avisa_que_se_confirme_antes_de_despachar(self):
        _, ref, pid = pedir_con_link("p-tardio")
        with db.db() as con:
            con.execute("UPDATE pedidos SET estado_pago='EXPIRADO' WHERE id=?", (pid,))
        with mock.patch("bot.whatsapp.enviar"):
            pagos.procesar_evento_pago("don-mario", evento(ref, "APPROVED", 5900000, tx_id="tx-p-tardio"))
        self.assertIn("Pagó tarde", self.vivo())

    def test_tiempo_de_entrega_se_cambia_en_el_panel(self):
        datos = {"csrf": self.csrf, "nombre": NEGOCIO["nombre"], "efectivo": "on", "minutos_expira": "20",
                 "tiempo_entrega": "1 hora"}
        for num, zona in NEGOCIO["zonas"].items():
            datos.update({f"zona_nombre_{num}": zona["nombre"], f"zona_costo_{num}": zona["costo"],
                          f"zona_minimo_{num}": zona["minimo"]})
        for d in range(7):
            datos.update({f"abre_{d}": "11:00", f"cierra_{d}": "22:00"})
        original = config.NEGOCIOS["don-mario"]
        try:
            self.c.post("/panel/negocio", data=datos)
            self.assertEqual(config.NEGOCIOS["don-mario"]["tiempo_entrega"], "1 hora")
            self.assertIn('value="1 hora"', self.c.get("/panel/negocio").get_data(as_text=True))
        finally:
            negocios.guardar("don-mario", original)


class TestTiempoDeEntrega(unittest.TestCase):
    def test_cada_restaurante_promete_su_tiempo(self):
        n = {**NEGOCIO, "tiempo_entrega": "1 hora"}
        s = {"pago": "efectivo", "carrito": {1: 1}, "zona": 1, "paga_con": 0}
        self.assertIn("1 hora", textos.texto_confirmacion(n, s))
        self.assertIn("1 hora", textos.texto_resultado_pago(n, {"estado": "APROBADO", "tardio": False}))
        self.assertNotIn("40 minutos", textos.texto_confirmacion(n, s))

    def test_sin_configurar_usa_el_tiempo_por_defecto(self):
        n = {k: v for k, v in NEGOCIO.items() if k != "tiempo_entrega"}
        self.assertEqual(textos.tiempo_entrega(n), config.TIEMPO_ENTREGA)


class TestRegistros(unittest.TestCase):
    PEDIDO = ["hola", "1", "2", "0", "Ana Perez", "1", "Calle 10 #5-20", "1", "exacto", "si"]

    def consola(self, telefono):
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida), mock.patch("bot.whatsapp.enviar"):
            conversar(telefono, self.PEDIDO)
        return salida.getvalue()

    def test_los_datos_del_cliente_no_quedan_en_los_registros(self):
        with mock.patch.dict("os.environ"):
            __import__("os").environ.pop("AVISOS_EN_CONSOLA", None)
            self.assertEqual(self.consola("573009990001"), "")

    def test_el_simulador_si_los_muestra(self):
        with mock.patch.dict("os.environ", {"AVISOS_EN_CONSOLA": "1"}):
            self.assertIn("NUEVO PEDIDO", self.consola("573009990002"))


if __name__ == "__main__":
    unittest.main()
