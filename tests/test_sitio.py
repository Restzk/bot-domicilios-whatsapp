import json
import os
import tempfile
import unittest
from unittest import mock

from app import crear_app
from bot import sitio


class TestSitio(unittest.TestCase):
    def test_pagina_y_politica_con_los_datos_del_restaurante(self):
        c = crear_app().test_client()  # usa el sitio.json del repositorio
        inicio = c.get("/")
        self.assertEqual(inicio.status_code, 200)
        html = inicio.get_data(as_text=True)
        self.assertIn("Bambino&#39;s Pizza", html)
        self.assertIn("https://wa.me/573117411155", html)
        self.assertIn("Carrera 32 # 14C-05", html)
        politica = c.get("/privacidad")
        self.assertEqual(politica.status_code, 200)
        texto = politica.get_data(as_text=True)
        for frase in ("Ley 1581 de 2012", "C.C. 51.913.038", "administracionpizza@gmail.com", "borrar mis datos"):
            self.assertIn(frase, texto)
        self.assertIn("default-src 'none'", politica.headers["Content-Security-Policy"])
        self.assertEqual(politica.headers["X-Frame-Options"], "DENY")

    def test_funciona_sin_clave_del_panel_y_sin_cookie(self):
        with mock.patch.dict(os.environ, {"PANEL_SECRET_KEY": ""}):
            c = crear_app().test_client()
        for ruta in ("/", "/privacidad"):
            r = c.get(ruta)
            self.assertEqual(r.status_code, 200)
            self.assertNotIn("Set-Cookie", r.headers)

    def test_sin_archivo_las_paginas_no_existen(self):
        with mock.patch.dict(os.environ, {"SITIO_ARCHIVO": "/no/existe.json"}):
            c = crear_app().test_client()
        self.assertEqual(c.get("/").status_code, 404)
        self.assertEqual(c.get("/privacidad").status_code, 404)
        self.assertEqual(c.get("/salud").status_code, 200)  # el resto del bot sigue igual

    def test_archivo_incompleto_o_danado_no_publica_nada(self):
        with tempfile.TemporaryDirectory() as carpeta:
            incompleto = os.path.join(carpeta, "a.json")
            with open(incompleto, "w", encoding="utf-8") as f:
                json.dump({"nombre": "Solo nombre"}, f)
            danado = os.path.join(carpeta, "b.json")
            with open(danado, "w", encoding="utf-8") as f:
                f.write("{no es json")
            self.assertIsNone(sitio.cargar(incompleto))
            self.assertIsNone(sitio.cargar(danado))

    def test_los_datos_se_escapan(self):
        with open("sitio.json", encoding="utf-8") as f:
            datos = json.load(f)
        datos["frase"] = "<script>alert(1)</script>"
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump(datos, f)
        try:
            with mock.patch.dict(os.environ, {"SITIO_ARCHIVO": f.name}):
                html = crear_app().test_client().get("/").get_data(as_text=True)
        finally:
            os.unlink(f.name)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;", html)


if __name__ == "__main__":
    unittest.main()
