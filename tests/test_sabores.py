"""Pruebas de los helados con sabores: el producto pide N bolas y el cliente elige el sabor de cada una."""
import json
import unittest

from bot import config, db, flujo, panel
from bot.calculos import items_del_carrito, sabores_elegidos
from bot.textos import nombre_con_extras, sabores_en_texto
from bot.whatsapp import ConLista
from tests.test_listas import Base, TELEFONO

SABORES = ["Mandarina", "Chocolate", "Vainilla", "Brownie"]
MENU = {
    1: {"nombre": "Vaso Doble", "precio": 6500, "categoria": "Helados", "descripcion": "2 bolas, barquillo, 1 topping",
        "bolas": 2, "sabores": SABORES, "incluidas": 1,
        "adiciones": [{"nombre": "Maní", "precio": 500}, {"nombre": "Coco", "precio": 500}]},
    2: {"nombre": "Cucurucho Sencillo", "precio": 4500, "categoria": "Helados", "bolas": 1, "sabores": SABORES},
    3: {"nombre": "Papas", "precio": 7000},
}


class TestSabores(Base):
    def setUp(self):
        self.preparar(MENU)

    def sesion(self):
        return db.cargar_sesion(self.NEGOCIO, TELEFONO)

    def test_pide_un_sabor_por_bola_y_luego_las_adiciones(self):
        r = self.di("hola", "1", "1")  # producto 1, una unidad
        self.assertIsInstance(r, ConLista)
        self.assertIn("bola 1 de 2", r)
        self.assertIn("1. Mandarina", r)
        r = self.di("2")
        self.assertIn("bola 2 de 2", r)
        self.assertIn("Llevas: Chocolate", r)
        r = self.di("lista:sabor:1:3")  # tocar en la lista
        self.assertIn("Sabores: Chocolate, Vainilla", r)
        self.assertIn("Le agregas algo", r)  # ahora las adiciones
        self.assertEqual(self.sesion()["estado"], "ADICIONES")

    def test_los_sabores_se_pueden_repetir_y_van_al_pedido(self):
        self.di("hola", "1", "2", "2", "2", "0")
        s = self.sesion()
        self.assertEqual(sabores_elegidos(config.NEGOCIOS[self.NEGOCIO], s, 1), ["Chocolate", "Chocolate"])
        item = items_del_carrito(config.NEGOCIOS[self.NEGOCIO], s)[0]
        self.assertEqual(item["sabores"], ["Chocolate", "Chocolate"])
        self.assertEqual(nombre_con_extras("Vaso Doble", [], item["sabores"]), "Vaso Doble [2 Chocolate]")

    def test_varios_numeros_en_un_mensaje(self):
        r = self.di("hola", "1", "1", "1,4")
        self.assertIn("Sabores: Mandarina, Brownie", r)

    def test_numero_que_no_existe_no_guarda_nada(self):
        r = self.di("hola", "1", "1", "9")
        self.assertIn("no está", r)
        self.assertEqual(self.sesion()["sabores"]["1"], [])
        self.assertEqual(self.sesion()["estado"], "SABORES")

    def test_mas_sabores_que_bolas_se_rechaza(self):
        r = self.di("hola", "2", "1", "1,2")  # el cucurucho sencillo solo tiene 1 bola
        self.assertIn("no está", r)
        self.assertEqual(self.sesion()["sabores"]["2"], [])

    def test_toque_de_una_lista_vieja_no_cambia_nada(self):
        self.di("hola", "1", "1")
        r = self.di("lista:sabor:2:1")  # sabor de OTRO producto
        self.assertIn("ya pasó", r)
        self.assertEqual(self.sesion()["sabores"]["1"], [])

    def test_sin_adiciones_queda_agregado(self):
        r = self.di("hola", "2", "1", "3")
        self.assertIn("Agregado", r)
        self.assertEqual(self.sesion()["estado"], "MENU")

    def test_un_producto_sin_bolas_sigue_como_siempre(self):
        r = self.di("hola", "3", "1")
        self.assertIn("Agregado", r)

    def test_el_menu_muestra_la_descripcion(self):
        self.assertIn("2 bolas, barquillo, 1 topping", self.di("hola"))

    def test_resumen_con_sabores(self):
        self.di("hola", "1", "1", "2,3", "0")
        self.assertIn("Vaso Doble [Chocolate, Vainilla]", flujo._texto_carrito(config.NEGOCIOS[self.NEGOCIO], self.sesion()))

    def test_sabor_que_el_dueno_quito_no_se_guarda(self):
        self.di("hola", "1", "1", "1,2", "0")
        negocio = {"menu": {1: {**MENU[1], "sabores": ["Fresa", "Coco"]}}}
        self.assertEqual(sabores_elegidos(negocio, self.sesion(), 1), [])

    def test_no_se_sugiere_un_producto_que_pide_sabores(self):
        n = {"menu": MENU, "sugerencias": [1, 3]}
        self.assertEqual(flujo.sugerencias_del_negocio(n), [3])


class TestSaboresEnElPanel(unittest.TestCase):
    def leer(self, **campos):
        form = {"nombre_1": "Vaso", "precio_1": "6500", **{f"{k}_1": v for k, v in campos.items()}}
        return panel._leer_producto(form, "1")

    def test_guarda_bolas_sabores_y_descripcion(self):
        p = self.leer(bolas="2", sabores="Chocolate, Vainilla, chocolate", descripcion="2 bolas y barquillo")
        self.assertEqual((p["bolas"], p["sabores"], p["descripcion"]), (2, ["Chocolate", "Vainilla"], "2 bolas y barquillo"))

    def test_sin_sabores_no_guarda_bolas(self):
        self.assertNotIn("bolas", self.leer(bolas="2"))

    def test_rechaza_demasiados_sabores_o_enlaces(self):
        self.assertIsNone(self.leer(bolas="1", sabores=",".join(f"S{i}" for i in range(11))))
        self.assertIsNone(self.leer(bolas="1", sabores="Choco", descripcion="mira http://malo.com"))
        self.assertIsNone(self.leer(bolas="20", sabores="Choco"))


class TestMenuDeBambinos(unittest.TestCase):
    def test_los_helados_estan_completos(self):
        with open("restaurantes/bambinos.json", encoding="utf-8") as f:
            menu = json.load(f)["menu"]
        helados = {v["nombre"]: v for v in menu.values() if v["categoria"] == "Helados"}
        self.assertEqual({n: (v["precio"], v["bolas"]) for n, v in helados.items()}, {
            "Vaso de Helado Sencillo": (4500, 1), "Vaso de Helado Doble": (6500, 2), "Super Vaso de Helado": (13000, 5),
            "Cucurucho Sencillo": (4500, 1), "Cucurucho Doble": (6500, 2), "Estrella": (12000, 3),
            "Copa Queso": (11000, 1), "Banana Split": (13000, 3)})
        for v in helados.values():
            self.assertEqual(len(v["sabores"]), 10)
            self.assertTrue(v["descripcion"])


if __name__ == "__main__":
    unittest.main()
