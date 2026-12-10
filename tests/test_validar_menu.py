"""Pruebas de negocios.validar_menu: precios de productos (>= 1) y de adiciones (>= 0)."""
import json
import unittest
from pathlib import Path

from bot import negocios

RAIZ = Path(__file__).resolve().parent.parent


def menu_con(precio, adiciones=None):
    producto = {"nombre": "Hamburguesa", "precio": precio}
    if adiciones is not None:
        producto["adiciones"] = adiciones
    return {1: producto}


class TestValidarMenu(unittest.TestCase):
    def test_producto_precio_cero_se_rechaza(self):
        with self.assertRaises(ValueError) as ctx:
            negocios.validar_menu(menu_con(0))
        self.assertIn("Hamburguesa", str(ctx.exception))

    def test_producto_precio_negativo_se_rechaza(self):
        with self.assertRaises(ValueError):
            negocios.validar_menu(menu_con(-500))

    def test_adicion_precio_negativo_se_rechaza(self):
        with self.assertRaises(ValueError) as ctx:
            negocios.validar_menu(menu_con(10000, [{"nombre": "Queso", "precio": -1}]))
        self.assertIn("Queso", str(ctx.exception))

    def test_adicion_precio_cero_es_valida(self):
        negocios.validar_menu(menu_con(10000, [{"nombre": "Salsa", "precio": 0}]))

    def test_booleano_y_decimal_se_rechazan(self):
        for precio in (True, 12.5):
            with self.assertRaises(ValueError):
                negocios.validar_menu(menu_con(precio))
        with self.assertRaises(ValueError):
            negocios.validar_menu(menu_con(10000, [{"nombre": "Salsa", "precio": False}]))

    def test_desde_json_rechaza_precio_cero(self):
        texto = json.dumps({"menu": {"1": {"nombre": "Gratis", "precio": 0}}})
        with self.assertRaises(ValueError):
            negocios.desde_json(texto)

    def test_menu_valido_bambinos_sigue_cargando(self):
        texto = (RAIZ / "restaurantes" / "bambinos.json").read_text(encoding="utf-8")
        n = negocios.desde_json(texto)
        self.assertTrue(n["menu"])


if __name__ == "__main__":
    unittest.main()
