import sqlite3
import unittest
from unittest import mock

from bot import config, db, dueno, flujo, notificaciones, pagos, whatsapp
from tests.test_flujo import VIERNES_7PM, conversar, ultimo_pedido
from tests.test_pagos import evento, pedir_con_link

NEGOCIO = config.NEGOCIOS["don-mario"]
HASTA_CONFIRMAR = ["hola", "1", "1", "0", "ana", "1", "Calle 10 #5-20", "1", "exacto"]  # efectivo, $31.000


def comando(texto):
    return dueno.manejar("don-mario", NEGOCIO, texto)


class TestNotas(unittest.TestCase):
    def test_nota_para_la_cocina_llega_al_pedido(self):
        tel = "f-nota"
        r = conversar(tel, HASTA_CONFIRMAR)
        self.assertIn("escribe una nota", r)
        r = conversar(tel, ["sin cebolla por favor"])
        self.assertIn("📝 Nota: sin cebolla por favor", r)
        r = conversar(tel, ["mejor con extra queso"])            # la nota nueva reemplaza la anterior
        self.assertIn("📝 Nota: mejor con extra queso", r)
        conversar(tel, ["si"])
        self.assertEqual(ultimo_pedido(tel)["notas"], "mejor con extra queso")

    def test_variantes_de_si_confirman(self):
        conversar("f-sii", HASTA_CONFIRMAR)
        self.assertIn("Pedido confirmado", conversar("f-sii", ["Siii"]))


class TestAgotados(unittest.TestCase):
    def tearDown(self):
        db.marcar_agotado("don-mario", 5, False)

    def test_producto_agotado_no_se_puede_pedir(self):
        self.assertIn("agotado", comando("agotado 5")[0])
        r = conversar("f-agotado", ["hola"])
        self.assertIn("~Gaseosa 400ml~ - AGOTADO", r)
        self.assertIn("está agotado por hoy", conversar("f-agotado", ["5"]))
        self.assertIn("AGOTADO", comando("menu")[0])
        comando("disponible 5")
        self.assertIn("¿Cuántas unidades", conversar("f-agotado", ["5"]))

    def test_se_agota_mientras_el_cliente_pide(self):
        tel = "f-se-agota"
        conversar(tel, ["hola", "1", "1", "5", "2", "0", "ana", "1", "Calle 10 #5-20", "1", "exacto"])
        comando("agotado 5")
        r = conversar(tel, ["si"])
        self.assertIn("Se acaba de agotar: Gaseosa 400ml", r)
        self.assertNotIn("Gaseosa", r.split("Lo quité")[1])     # ya no está en el resumen
        conversar(tel, ["si"])
        self.assertNotIn("Gaseosa", ultimo_pedido(tel)["items"])

    def test_producto_que_no_existe(self):
        self.assertIn("No hay producto 99", comando("agotado 99")[0])


class TestUbicacion(unittest.TestCase):
    def test_ubicacion_en_el_paso_de_direccion(self):
        tel = "f-ubic"
        conversar(tel, ["hola", "1", "1", "0", "ana", "1"])
        r = flujo.recibir_ubicacion("don-mario", tel, 4.6097, -74.0817)
        self.assertIn("escribe la dirección o una referencia", r)
        conversar(tel, ["Casa azul, al lado de la tienda", "1", "exacto"])
        self.assertIn("ubicación enviada", conversar(tel, ["sin salsa"]))
        conversar(tel, ["si"])
        self.assertEqual(ultimo_pedido(tel)["ubicacion"], "4.609700,-74.081700")

    def test_ubicacion_con_direccion_de_whatsapp_avanza_al_pago(self):
        tel = "f-ubic-dir"
        conversar(tel, ["hola", "1", "1", "0", "ana", "1"])
        r = flujo.recibir_ubicacion("don-mario", tel, "4.6", "-74.08", "Edificio Torre 3 Calle 80")
        self.assertIn("¿Cómo prefieres pagar?", r)

    def test_ubicacion_despues_del_pedido_se_le_pasa_al_dueno(self):
        tel = "f-ubic-fin"
        conversar(tel, HASTA_CONFIRMAR + ["si"])
        with mock.patch("bot.notificaciones.ubicacion_recibida") as aviso:
            r = flujo.recibir_ubicacion("don-mario", tel, 4.6, -74.08)
        self.assertIn("Le pasamos tu ubicación", r)
        aviso.assert_called_once()
        self.assertEqual(ultimo_pedido(tel)["ubicacion"], "4.600000,-74.080000")

    def test_ubicacion_invalida(self):
        self.assertIn("No pude leer", flujo.recibir_ubicacion("don-mario", "f-x", "abc", "1"))
        self.assertIn("No pude leer", flujo.recibir_ubicacion("don-mario", "f-x", 200, 1))


class TestEntrega(unittest.TestCase):
    def test_salio_avisa_al_cliente(self):
        tel = "f-salio"
        conversar(tel, HASTA_CONFIRMAR + ["si"])
        pid = ultimo_pedido(tel)["id"]
        respuesta, avisos = comando(f"salió {pid}")
        self.assertIn("en camino", respuesta)
        self.assertEqual(avisos[0][0], tel)
        self.assertIn("Ten listos $31.000 en efectivo", avisos[0][1])
        self.assertIn("ya estaba marcado", comando(f"salio {pid}")[0])
        self.assertIn("EN CAMINO", comando("pedidos")[0])

    def test_no_sale_si_no_esta_pagado(self):
        tel = "f-salio-pend"
        conversar(tel, ["hola", "3", "2", "0", "ana", "1", "Calle 10 #5-20", "2", "si"])  # transferencia
        pid = ultimo_pedido(tel)["id"]
        respuesta, avisos = comando(f"salio {pid}")
        self.assertIn("todavía no está pagado", respuesta)
        self.assertEqual(avisos, [])

    def test_cancelar_pedido_pagado_recuerda_devolver_la_plata(self):
        _, ref, pid = pedir_con_link("f-cancel-pagado")
        pagos.procesar_evento_pago("don-mario", evento(ref, "APPROVED", 5900000, tx_id="c-1"))
        respuesta, avisos = comando(f"cancelar {pid}")
        self.assertIn("Devuélvele el dinero", respuesta)
        self.assertIn("Te devolveremos el dinero", avisos[0][1])
        self.assertIn("ya estaba cancelado", comando(f"cancelar {pid}")[0])
        self.assertNotIn(f"#{pid} ", comando("pedidos")[0])      # ya no aparece por atender

    def test_pago_que_llega_despues_de_cancelar_se_marca_tardio(self):
        _, ref, pid = pedir_con_link("f-cancel-luego-paga")
        comando(f"cancelar {pid}")
        _, res = pagos.procesar_evento_pago("don-mario", evento(ref, "APPROVED", 5900000, tx_id="c-2"))
        self.assertTrue(res["tardio"])

    def test_pedido_de_otro_negocio_no_se_toca(self):
        self.assertIn("No encuentro", comando("salio 999999")[0])
        self.assertIn("No encuentro", comando("cancelar 999999")[0])


class TestResumen(unittest.TestCase):
    def test_resumen_de_ventas(self):
        demo = {**NEGOCIO, "nombre": "Demo Resumen", "phone_id": "PHONE_DEMO", "dueno_telefono": None}
        with mock.patch.dict(config.NEGOCIOS, {"resumen-prueba": demo}):
            for tel in ("r-1", "r-2"):
                for m in HASTA_CONFIRMAR + ["si"]:
                    flujo.handle_message("resumen-prueba", tel, m, VIERNES_7PM)
            for m in ["hola", "2", "1", "0", "luis", "1", "Calle 9 #9-9", "2", "si"]:  # transferencia pendiente
                flujo.handle_message("resumen-prueba", "r-3", m, VIERNES_7PM)
            r = dueno.manejar("resumen-prueba", demo, "resumen")[0]
            self.assertIn("Pedidos: 2   Vendido: *$62.000*", r)
            self.assertIn("2 x Pizza Margarita", r)
            self.assertIn("Pagos pendientes: 1 ($35.000)", r)
            self.assertIn("últimos 7 días", dueno.manejar("resumen-prueba", demo, "resumen semana")[0])
        self.assertIn("Todavía no hay pedidos", dueno.manejar("vacio", demo, "resumen")[0])


class TestPlantillaAlDueno(unittest.TestCase):
    def test_si_el_mensaje_normal_falla_se_usa_la_plantilla(self):
        negocio = {**NEGOCIO, "dueno_telefono": "573000000001", "plantilla_aviso": "aviso_pedido"}
        with mock.patch("bot.whatsapp.enviar", return_value=False), \
                mock.patch("bot.whatsapp.enviar_plantilla") as plantilla:
            notificaciones._avisar(negocio, "linea 1\nlinea 2", resumen="Nuevo pedido #7")
        plantilla.assert_called_once_with("PHONE_ID_DE_DON_MARIO", "573000000001", "aviso_pedido", "es",
                                          ["Nuevo pedido #7"])

    def test_si_el_mensaje_normal_llega_no_se_gasta_plantilla(self):
        negocio = {**NEGOCIO, "dueno_telefono": "573000000001", "plantilla_aviso": "aviso_pedido"}
        with mock.patch("bot.whatsapp.enviar", return_value=True), \
                mock.patch("bot.whatsapp.enviar_plantilla") as plantilla:
            notificaciones._avisar(negocio, "hola")
        plantilla.assert_not_called()

    def test_parametros_de_plantilla_sin_saltos_de_linea(self):
        with mock.patch("bot.whatsapp._mandar") as mandar:
            whatsapp.enviar_plantilla("P", "T", "aviso", "es", ["uno\ndos     tres\t"])
        texto = mandar.call_args.args[2]["template"]["components"][0]["parameters"][0]["text"]
        self.assertEqual(texto, "uno · dos tres")


class TestMigracion(unittest.TestCase):
    def test_base_de_una_version_anterior_recibe_las_columnas_nuevas(self):
        con = sqlite3.connect(":memory:")
        con.row_factory = sqlite3.Row
        con.execute("CREATE TABLE pedidos (id INTEGER PRIMARY KEY, total INTEGER)")
        db._agregar_columna(con, "pedidos", "notas TEXT")
        db._agregar_columna(con, "pedidos", "notas TEXT")  # dos veces no falla
        self.assertIn("notas", {f["name"] for f in con.execute("PRAGMA table_info(pedidos)")})


if __name__ == "__main__":
    unittest.main()
