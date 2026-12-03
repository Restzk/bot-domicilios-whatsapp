"""Pruebas de las pizzas mitad y mitad: dos sabores de la misma categoría en una pizza."""
from bot import config, db
from bot.calculos import items_del_carrito, nombre_mitades, precio_unidad
from bot.textos import nombre_con_extras
from tests.test_listas import Base, TELEFONO

MENU = {
    1: {"nombre": "Hawaiana · Junior", "precio": 32000, "categoria": "Junior", "mitades": True,
        "adiciones": [{"nombre": "Queso", "precio": 8500}]},
    2: {"nombre": "Pepperoni · Junior", "precio": 34000, "categoria": "Junior", "mitades": True},
    3: {"nombre": "Napolitana · Junior", "precio": 32000, "categoria": "Junior", "mitades": True},
    4: {"nombre": "Hawaiana · Porción", "precio": 9500, "categoria": "Porción"},
    5: {"nombre": "Papas", "precio": 7000, "categoria": "Otros"},
}


class TestMitades(Base):
    def setUp(self):
        self.preparar(MENU)

    def sesion(self):
        return db.cargar_sesion(self.NEGOCIO, TELEFONO)

    def negocio(self):
        return config.NEGOCIOS[self.NEGOCIO]

    def test_pregunta_entera_o_mitad_y_mitad(self):
        r = self.di("hola", "1", "1")  # producto 1, 1 unidad
        self.assertIn("mitad y mitad", r)
        self.assertIn("2. Mitad Hawaiana + mitad Napolitana", r)  # solo los de su categoría
        self.assertNotIn("Porción", r)
        self.assertEqual(self.sesion()["estado"], "MITADES")

    def test_mitad_y_mitad_nombre_y_precio_el_mas_caro(self):
        self.di("hola", "1", "1", "1")  # otra mitad: la 1ª opción = Pepperoni (producto 2)
        s = self.sesion()
        self.assertEqual(s["mitades"]["1"], 2)
        item = items_del_carrito(self.negocio(), s)[0]
        self.assertEqual(item["mitad"], "Pepperoni · Junior")
        self.assertEqual(item["precio"], 34000)
        self.assertEqual(nombre_con_extras(item["nombre"], [], None, item["mitad"]), "Hawaiana / Pepperoni · Junior")

    def test_entera_con_cero(self):
        r = self.di("hola", "1", "1", "0")
        self.assertEqual(precio_unidad(self.negocio(), self.sesion(), 1), 32000)
        self.assertNotIn("mitad", items_del_carrito(self.negocio(), self.sesion())[0])

    def test_numero_que_no_existe_se_rechaza(self):
        r = self.di("hola", "1", "1", "9")
        self.assertIn("no está", r)
        self.assertEqual(self.sesion()["estado"], "MITADES")

    def test_despues_siguen_las_adiciones(self):
        r = self.di("hola", "1", "1", "2")  # mitad Napolitana
        self.assertIn("Mitad y mitad: Hawaiana / Napolitana · Junior", r)
        self.assertEqual(self.sesion()["estado"], "ADICIONES")

    def test_producto_sin_mitades_sigue_igual(self):
        r = self.di("hola", "5", "1")
        self.assertIn("Agregado", r)

    def test_nombre_de_mitades_con_tamanos_distintos(self):
        self.assertEqual(nombre_mitades("A · Junior", "B · Mediana"), "A · Junior / B · Mediana")
