"""Pruebas del menú por categorías y de las listas para tocar de WhatsApp."""
import unittest
from unittest import mock

from app import procesar_mensaje
from bot import db, flujo, negocios, whatsapp
from bot.panel import MAX_CATEGORIA, _leer_producto
from bot.whatsapp import MAX_DESCRIPCION, MAX_FILAS, MAX_TITULO, ConLista

TELEFONO = "573005557711"


def negocio_con_menu(menu):
    n = negocios.plantilla("Listas", "listas-prueba")
    n["horario"] = {d: ("00:00", "00:00") for d in range(7)}  # abierto todo el día
    n["menu"] = menu
    return n


def menu_grande():
    """20 productos en 2 categorías: "Platos" no cabe en una sola lista."""
    menu = {i: {"nombre": f"Plato {i}", "precio": 10000, "categoria": "Platos"} for i in range(1, 16)}
    menu.update({i: {"nombre": f"Bebida {i}", "precio": 5000, "categoria": "Bebidas"} for i in range(16, 21)})
    return menu


class Base(unittest.TestCase):
    NEGOCIO = "listas-prueba"

    def preparar(self, menu):
        negocios.guardar(self.NEGOCIO, negocio_con_menu(menu))
        db.borrar_sesion(self.NEGOCIO, TELEFONO)
        self.addCleanup(db.borrar_sesion, self.NEGOCIO, TELEFONO)
        for num in menu:
            db.marcar_agotado(self.NEGOCIO, num, False)

    def di(self, *mensajes):
        respuesta = None
        for m in mensajes:
            respuesta = flujo.handle_message(self.NEGOCIO, TELEFONO, m)
        return respuesta


class TestCategorias(Base):
    def setUp(self):
        self.preparar(menu_grande())

    def test_primero_se_ven_las_categorias(self):
        r = self.di("hola")
        self.assertIn("1. Platos", r)
        self.assertNotIn("Plato 1", r)
        self.assertEqual([f["title"] for f in r.filas], ["Platos", "Bebidas"])
        self.assertIn("Bienvenido", r.cuerpo)  # el saludo y el aviso de privacidad no se pierden en la lista
        self.assertIn("🔒", r.cuerpo)

    def test_pedir_tocando_sin_escribir_numeros(self):
        self.di("hola")
        r = self.di("lista:categoria:2")
        self.assertIn("lista:producto:16", [f["id"] for f in r.filas])
        self.assertIn("¿Cuántas", self.di("lista:producto:16"))
        r = self.di("2")
        self.assertIn("Agregado", r)
        self.assertIn("lista:terminar", [f["id"] for f in r.filas])  # con algo en el carrito ya puede terminar
        self.assertIn("nombre", self.di("lista:terminar"))
        self.assertEqual(db.cargar_sesion(self.NEGOCIO, TELEFONO)["carrito"], {16: 2})

    def test_pedir_escribiendo_numeros(self):
        self.assertIn("16. Bebida 16", self.di("hola", "2"))
        self.assertIn("¿Cuántas", self.di("16"))
        self.assertIn("Agregado", self.di("1"))
        self.assertIn("nombre", self.di("0"))

    def test_volver_a_las_categorias(self):
        self.di("hola", "2")
        self.assertIn("1. Platos", self.di("volver"))
        self.assertIn("Plato 1", self.di("1"))

    def test_numero_que_no_es_categoria(self):
        self.assertIn("No entendí", self.di("hola", "9"))

    def test_categoria_que_no_cabe_se_divide_en_paginas(self):
        self.di("hola")
        primera = self.di("lista:categoria:1")
        self.assertLessEqual(len(primera.filas), MAX_FILAS)
        mas = next(f for f in primera.filas if "Ver más" in f["title"])
        segunda = self.di(mas["id"])
        self.assertLessEqual(len(segunda.filas), MAX_FILAS)
        vistos = set()
        pagina = primera
        for _ in range(3):  # sumando las páginas aparecen todos, y "Ver más" da la vuelta
            vistos |= {f["id"] for f in pagina.filas if f["id"].startswith("lista:producto:")}
            pagina = self.di(next(f for f in pagina.filas if "Ver más" in f["title"])["id"])
        self.assertEqual(vistos, {f"lista:producto:{i}" for i in range(1, 16)})

    def test_agotados_no_se_ofrecen_en_la_lista(self):
        db.marcar_agotado(self.NEGOCIO, 16, True)
        self.di("hola")
        r = self.di("lista:categoria:2")
        self.assertNotIn("lista:producto:16", [f["id"] for f in r.filas])
        self.assertIn("~Bebida 16~ - AGOTADO", r)
        self.assertIn("agotado", self.di("lista:producto:16"))  # tocar una lista vieja tampoco sirve

    def test_lista_vieja_no_se_guarda_como_nombre(self):
        self.di("hola", "lista:categoria:2", "lista:producto:16", "1", "lista:terminar")
        self.assertIn("Esa lista ya pasó", self.di("lista:producto:16"))
        s = db.cargar_sesion(self.NEGOCIO, TELEFONO)
        self.assertEqual(s["estado"], "NOMBRE")
        self.assertNotIn("nombre", s)

    def test_lista_vieja_no_cuenta_como_cantidad(self):
        self.di("hola", "lista:categoria:2", "lista:producto:16")
        self.di("lista:categoria:1")
        s = db.cargar_sesion(self.NEGOCIO, TELEFONO)
        self.assertEqual((s["estado"], s["carrito"]), ("MENU", {}))

    def test_opciones_inventadas_no_rompen_nada(self):
        self.di("hola")
        for rara in ("lista:producto:9999", "lista:categoria:9999", "lista:categoria", "lista:producto", "lista:nada"):
            self.assertTrue(self.di(rara))

    def test_si_el_dueno_borra_la_categoria(self):
        self.di("hola", "2")
        negocios.guardar(self.NEGOCIO, negocio_con_menu({k: v for k, v in menu_grande().items() if k < 16}))
        self.di("9")  # el siguiente mensaje ya no se atasca en una categoría que no existe
        self.assertNotIn("categoria", db.cargar_sesion(self.NEGOCIO, TELEFONO))


class TestMenuCorto(Base):
    def test_diez_o_menos_se_ven_todos_juntos(self):
        self.preparar({i: {"nombre": f"Plato {i}", "precio": 1000, "categoria": "A" if i < 5 else "B"} for i in range(1, 11)})
        r = self.di("hola")
        self.assertIn("*A*", r)  # con títulos, pero sin un paso de más
        self.assertIn("10. Plato 10", r)
        self.assertEqual(len(r.filas), 10)
        self.assertIn("¿Cuántas", self.di("10"))

    def test_muchos_productos_sin_categorias(self):
        self.preparar({i: {"nombre": f"Plato {i}", "precio": 1000} for i in range(1, 21)})
        r = self.di("hola")
        self.assertIn("20. Plato 20", r)
        self.assertLessEqual(len(r.filas), MAX_FILAS)
        self.assertIn("Ver más", r.filas[-1]["title"])
        self.assertIn("¿Cuántas", self.di("20"))

    def test_nombre_largo_se_recorta_y_se_ve_completo_en_la_descripcion(self):
        nombre = "Bandeja paisa especial con chicharrón y aguacate"
        self.preparar({1: {"nombre": nombre, "precio": 30000}})
        fila = self.di("hola").filas[0]
        self.assertLessEqual(len(fila["title"]), MAX_TITULO)
        self.assertLessEqual(len(fila["description"]), MAX_DESCRIPCION)
        self.assertIn(nombre, fila["description"])

    def test_todos_agotados_y_carrito_vacio_no_manda_lista_vacia(self):
        self.preparar({1: {"nombre": "Arepa", "precio": 3000}})
        db.marcar_agotado(self.NEGOCIO, 1, True)
        r = self.di("hola")
        self.assertEqual(r.filas, [])
        with mock.patch("bot.whatsapp._mandar", return_value=True) as mandar:
            whatsapp.enviar("P", TELEFONO, r)
        self.assertEqual(mandar.call_args.args[2]["type"], "text")


class TestEnvio(unittest.TestCase):
    MENSAJE = ConLista("1. Arepa", "Toca", [whatsapp.fila("lista:producto:1", "Arepa", "$3.000")])

    def test_manda_la_lista_con_el_formato_de_meta(self):
        with mock.patch("bot.whatsapp._mandar", return_value=True) as mandar:
            self.assertTrue(whatsapp.enviar("P", TELEFONO, self.MENSAJE))
        contenido = mandar.call_args.args[2]
        self.assertEqual(contenido["type"], "interactive")
        self.assertEqual(contenido["interactive"]["type"], "list")
        self.assertEqual(contenido["interactive"]["body"]["text"], "Toca")
        self.assertEqual(contenido["interactive"]["action"]["button"], whatsapp.BOTON_LISTA)
        self.assertLessEqual(len(whatsapp.BOTON_LISTA), 20)
        self.assertEqual(contenido["interactive"]["action"]["sections"][0]["rows"][0]["id"], "lista:producto:1")

    def test_si_meta_rechaza_la_lista_manda_el_texto_numerado(self):
        with mock.patch("bot.whatsapp._mandar", side_effect=[False, True]) as mandar:
            self.assertTrue(whatsapp.enviar("P", TELEFONO, self.MENSAJE))
        self.assertEqual(mandar.call_args.args[2], {"type": "text", "text": {"body": "1. Arepa"}})

    def test_cuerpo_muy_largo_manda_el_texto(self):
        largo = ConLista("texto", "x" * (whatsapp.MAX_CUERPO + 1), self.MENSAJE.filas)
        with mock.patch("bot.whatsapp._mandar", return_value=True) as mandar:
            whatsapp.enviar("P", TELEFONO, largo)
        self.assertEqual(mandar.call_args.args[2]["type"], "text")

    def test_un_aviso_delante_conserva_la_lista(self):
        r = "Aviso. " + self.MENSAJE
        self.assertIsInstance(r, ConLista)
        self.assertEqual((str(r), r.cuerpo), ("Aviso. 1. Arepa", "Aviso. Toca"))


class TestWebhook(Base):
    def test_toque_de_lista_que_llega_de_meta(self):
        self.preparar(menu_grande())
        self.di("hola")
        msg = {"from": TELEFONO, "id": "wamid.lista-1", "type": "interactive",
               "interactive": {"type": "list_reply", "list_reply": {"id": "lista:categoria:2", "title": "Bebidas"}}}
        with mock.patch("bot.whatsapp.enviar") as enviar:
            procesar_mensaje("P", self.NEGOCIO, msg)
        self.assertIn("lista:producto:16", [f["id"] for f in enviar.call_args.args[2].filas])


class TestPanel(unittest.TestCase):
    def test_leer_la_categoria_del_formulario(self):
        bien = {"nombre_1": "Arepa", "precio_1": "3000", "categoria_1": "  Para   picar "}
        self.assertEqual(_leer_producto(bien, "1"), {"nombre": "Arepa", "precio": 3000, "categoria": "Para picar"})
        sin_categoria = {"nombre_1": "Arepa", "precio_1": "3000"}
        self.assertEqual(_leer_producto(sin_categoria, "1"), {"nombre": "Arepa", "precio": 3000})
        muy_larga = {**sin_categoria, "categoria_1": "x" * (MAX_CATEGORIA + 1)}
        self.assertIsNone(_leer_producto(muy_larga, "1"))


if __name__ == "__main__":
    unittest.main()
