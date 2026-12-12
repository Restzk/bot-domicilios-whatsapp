"""Cliente que ya compró: no se le vuelve a pedir el nombre y se le ofrece su última dirección."""
import unittest

from tests.test_fidelidad import PEDIDO, crear_negocio, hablar, pedido_de

NEGOCIO = "fx-datos"


class TestDatosGuardados(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        crear_negocio(NEGOCIO)

    def test_cliente_nuevo_si_da_nombre_y_direccion(self):
        r = hablar(NEGOCIO, "dg-nuevo", ["hola", "1", "1", "1", "0"])
        self.assertIn("A nombre de quién", r)

    def test_cliente_que_vuelve_salta_nombre_y_confirma_direccion(self):
        hablar(NEGOCIO, "dg-1", PEDIDO + ["si"])
        r = hablar(NEGOCIO, "dg-1", ["hola", "1", "1", "1", "0"])
        self.assertIn("Hola de nuevo, Ana", r)
        self.assertIn("misma dirección", r)
        self.assertIn("Calle 10 #5-20", r)
        self.assertNotIn("A nombre de quién", r)
        r = hablar(NEGOCIO, "dg-1", ["1"])  # misma dirección -> pago
        self.assertIn("¿Cómo prefieres pagar?", r)
        hablar(NEGOCIO, "dg-1", ["1", "exacto", "si"])
        p = pedido_de("dg-1")
        self.assertEqual((p["nombre"], p["direccion"]), ("Ana", "Calle 10 #5-20"))

    def test_puede_dar_otra_direccion(self):
        hablar(NEGOCIO, "dg-2", PEDIDO + ["si"])
        hablar(NEGOCIO, "dg-2", ["hola", "1", "1", "1", "0"])
        r = hablar(NEGOCIO, "dg-2", ["2"])
        self.assertIn("Centro", r)  # vuelve a la lista de zonas
        self.assertNotIn("misma dirección", r)


if __name__ == "__main__":
    unittest.main()
