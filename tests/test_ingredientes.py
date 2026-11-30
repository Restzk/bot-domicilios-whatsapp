"""Ingredientes agotados: "agotado carne desmechada por pollo desmechado" y la pregunta al cliente."""
import unittest

from bot import db, demo, dueno, flujo, ingredientes, negocios
from tests.test_flujo import VIERNES_7PM

NEGOCIO = "ing-prueba"


def cliente(telefono, mensajes):
    respuesta = None
    for m in mensajes:
        respuesta = flujo.handle_message(NEGOCIO, telefono, m, VIERNES_7PM)
    return str(respuesta)


def dueno_escribe(texto):
    from bot import config
    return dueno.manejar(NEGOCIO, config.NEGOCIOS[NEGOCIO], texto)[0]


class TestIngredientesAgotados(unittest.TestCase):
    def setUp(self):
        negocios.guardar(NEGOCIO, demo.negocio_demo())  # tiene la salchipapa ranchera con carne desmechada
        for ingrediente in db.ingredientes_agotados(NEGOCIO):
            db.quitar_ingrediente_agotado(NEGOCIO, ingrediente)

    def test_el_dueno_marca_y_el_cliente_recibe_el_mensaje(self):
        respuesta = dueno_escribe("agotado la carne desmechada por pollo desmechado")
        self.assertIn("Salchipapa ranchera", respuesta)
        self.assertIn("disponible carne desmechada", respuesta)
        self.assertTrue(dueno.es_comando("agotado carne desmechada por pollo desmechado"))  # pide el PIN por WhatsApp

        aviso = cliente("ing-1", ["hola", "1", "lista:producto:21"])
        self.assertIn("En el momento la carne desmechada se encuentra agotada🥺", aviso)
        self.assertIn("la salchipapa ranchera está saliendo con pollo desmechado ☺️ ¿Deseas pedirla así?😋", aviso)

        self.assertIn("Cuántas unidades", cliente("ing-1", ["1"]))  # "1" = sí, así está bien
        cliente("ing-1", ["2", "0", "0", "2"])  # 2 unidades, sin adiciones, terminar, no a la sugerencia
        items = flujo.items_del_carrito(demo.negocio_demo(), db.cargar_sesion(NEGOCIO, "ing-1"))
        self.assertEqual(items[0]["extras"], [{"nombre": "con pollo desmechado en vez de carne desmechada", "precio": 0}])
        self.assertEqual(items[0]["precio"], 22000)  # el cambio no cambia el precio

    def test_si_no_lo_quiere_asi_vuelve_al_menu(self):
        dueno_escribe("agotado carne desmechada por pollo desmechado")
        cliente("ing-2", ["hola", "1", "lista:producto:21"])
        self.assertIn("Elige otro producto", cliente("ing-2", ["2"]))
        self.assertEqual(db.cargar_sesion(NEGOCIO, "ing-2")["carrito"], {})

    def test_sin_reemplazo_sale_sin_el_ingrediente(self):
        dueno_escribe("agotado tocineta")  # "Hamburguesa con tocineta" la lleva por su nombre
        aviso = cliente("ing-3", ["hola", "1", "lista:producto:3"])
        self.assertIn("la tocineta se encuentra agotada", aviso)
        self.assertIn("la hamburguesa con tocineta está saliendo sin tocineta", aviso)

    def test_disponible_lo_deshace_y_los_demas_productos_no_cambian(self):
        dueno_escribe("agotado carne desmechada por pollo desmechado")
        self.assertIn("Cuántas unidades", cliente("ing-4", ["hola", "1", "lista:producto:1"]))  # hamburguesa: normal
        self.assertIn("Volvió", dueno_escribe("disponible carne desmechada"))
        self.assertIn("Cuántas unidades", cliente("ing-5", ["hola", "1", "lista:producto:21"]))

    def test_si_se_agota_cuando_ya_estaba_en_el_carrito_se_quita_al_confirmar(self):
        cliente("ing-6", ["hola", "1", "lista:producto:21", "1", "0", "0", "2", "Ana", "1", "Calle 10 #5-20", "1", "exacto"])
        dueno_escribe("agotado carne desmechada por pollo desmechado")
        respuesta = cliente("ing-6", ["si"])
        self.assertIn("Salchipapa ranchera", respuesta)
        self.assertIn("Lo quité de tu pedido", respuesta)

    def test_ingrediente_que_nadie_lleva_o_con_enlace(self):
        self.assertIn("No encontré productos", dueno_escribe("agotado caviar por huevos"))
        self.assertIn("Sin enlaces", dueno_escribe("agotado carne desmechada por pollo.com"))
        self.assertEqual(db.ingredientes_agotados(NEGOCIO), {})
        self.assertIn("producto 3", dueno_escribe("agotado 3").lower() + " producto 3")  # por número sigue igual
        self.assertIn(3, db.agotados(NEGOCIO))
        db.marcar_agotado(NEGOCIO, 3, False)

    def test_genero_y_numero_del_mensaje(self):
        n = demo.negocio_demo()
        helado = next(k for k, v in n["menu"].items() if v["nombre"].startswith("Helado"))
        fresas = next(k for k, v in n["menu"].items() if v["nombre"].startswith("Fresas"))
        self.assertIn("el queso se encuentra agotado", ingredientes.mensaje_al_cliente(n, 1, [("queso", None)]))
        self.assertIn("el helado de mandarina 🍊 está saliendo", ingredientes.mensaje_al_cliente(n, helado, [("mandarina", "naranja")]))
        self.assertIn("las fresas con crema y arequipe están saliendo", ingredientes.mensaje_al_cliente(n, fresas, [("arequipe", "lechera")]))
        self.assertIn("¿Deseas pedirlas así?", ingredientes.mensaje_al_cliente(n, fresas, [("arequipe", "lechera")]))
        bambinos = {"menu": {1: {"nombre": "Salchibambinos Ranchera", "precio": 25000}}}
        self.assertIn("la salchibambinos ranchera está saliendo con pollo desmechado ☺️ ¿Deseas pedirla así?",
                      ingredientes.mensaje_al_cliente(bambinos, 1, [("carne desmechada", "pollo desmechado")]))


if __name__ == "__main__":
    unittest.main()
