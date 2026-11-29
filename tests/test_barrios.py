"""Pruebas de: sticker de bienvenida, asesor al inicio y al final, buscador de barrios (muchas zonas) y comandos del
dueño por nombre de barrio, con los barrios que se cierran solos a cierta hora."""
import unittest
from datetime import datetime
from unittest import mock

from werkzeug.security import generate_password_hash

from app import crear_app
from bot import config, db, dueno, flujo, negocios, whatsapp, zonas
from tests.test_flujo import VIERNES_7PM, Z

CLAVE = "clave-larga-de-prueba-barrios"
BARRIOS = ["20 de Julio", "Acacias", "Alameda", "Belalcázar", "Boyacá", "Cámbulos", "Centro", "Champagnat",
           "Colón", "Eucarístico", "Junín", "Libertad", "Olímpico", "San Benito", "San Bosco", "San Fernando",
           "San Pascual", "Santa Elena", "Santa Fe", "Sucre", "Tequendama", "Valle del Lili"]


def crear_negocio(negocio_id, **cambios):
    n = negocios.plantilla(f"Prueba {negocio_id}", negocio_id)
    n["dueno_telefono"] = None
    n["menu"] = {1: {"nombre": "Pizza", "precio": 20000}}
    n["zonas"] = {i: {"nombre": nombre, "costo": 4000, "minimo": 0} for i, nombre in enumerate(BARRIOS, start=1)}
    n["zonas"][BARRIOS.index("Sucre") + 1]["horario"] = ("00:00", "20:00")
    n["zonas"][BARRIOS.index("San Benito") + 1]["horario"] = ("00:00", "21:00")
    n["zonas"][BARRIOS.index("Santa Elena") + 1]["nota"] = "Algunas direcciones pagan $3.000: te confirmamos."
    n.update(cambios)
    negocios.guardar(negocio_id, n)
    with db.db() as con:
        con.execute("DELETE FROM cierres WHERE negocio_id=?", (negocio_id,))
    return config.NEGOCIOS[negocio_id]


def num(nombre):
    return BARRIOS.index(nombre) + 1


def hablar(negocio_id, telefono, mensajes, ahora=VIERNES_7PM):
    r = None
    for m in mensajes:
        r = flujo.handle_message(negocio_id, telefono, m, ahora)
    return r


HASTA_BARRIO = ["hola", "1", "1", "0", "Ana"]


class TestSticker(unittest.TestCase):
    def test_el_saludo_trae_el_sticker_y_sale_primero(self):
        crear_negocio("fb-st", sticker="https://ejemplo.com/hola.webp")
        r = hablar("fb-st", "st-1", ["hola"])
        self.assertIsInstance(r, whatsapp.ConSticker)
        self.assertIn("Bienvenido", r)  # sigue siendo el mismo texto
        enviados = []
        with mock.patch.object(whatsapp, "_mandar", lambda p, to, c: enviados.append(c) or True):
            whatsapp.enviar("PHONE", "573001112233", r)
        self.assertEqual(enviados[0], {"type": "sticker", "sticker": {"link": "https://ejemplo.com/hola.webp"}})
        self.assertIn(enviados[1]["type"], ("text", "interactive"))  # y después el saludo

    def test_si_el_sticker_falla_el_saludo_sale_igual(self):
        crear_negocio("fb-st2", sticker="123456789")
        r = hablar("fb-st2", "st-2", ["hola"])
        enviados = []
        with mock.patch.object(whatsapp, "_mandar", lambda p, to, c: enviados.append(c) or c["type"] != "sticker"):
            self.assertTrue(whatsapp.enviar("PHONE", "573001112233", r))
        self.assertEqual(enviados[0]["sticker"], {"id": "123456789"})
        self.assertEqual(len(enviados), 2)

    def test_sticker_invalido_o_sin_sticker_no_manda_nada_raro(self):
        for malo in ("http://inseguro.com/a.webp", "https://x.com/a.png", "javascript:alert(1)", None):
            crear_negocio("fb-st3", sticker=malo)
            self.assertNotIsInstance(hablar("fb-st3", f"st-3-{malo}", ["hola"]), whatsapp.ConSticker)


class TestAsesor(unittest.TestCase):
    def test_opcion_3_al_inicio_y_recordatorio_al_final(self):
        crear_negocio("fb-as", recoger={"activo": True, "direccion": "Calle 85", "tiempo": "20 minutos"})
        r = hablar("fb-as", "as-1", ["hola"])
        self.assertIn("3. 👤 *Hablar con un asesor*", r)
        with mock.patch("bot.notificaciones.persona_pedida") as avisar:
            r = hablar("fb-as", "as-1", ["3"])
        self.assertIn("una persona te contactará", r)
        avisar.assert_called_once()
        r = hablar("fb-as", "as-2", ["hola", "1", "1", "1", "0", "Ana", "Centro", "Calle 10 #5-20", "1", "exacto", "si"])
        self.assertIn("Pedido confirmado", r)
        self.assertIn("Escribe *asesor* y te atiende una persona", r)


class TestBuscador(unittest.TestCase):
    def setUp(self):
        self.n = crear_negocio("fb-bus")

    def test_con_muchos_barrios_pide_escribir_o_ver_por_letras(self):
        r = hablar("fb-bus", "bu-1", HASTA_BARRIO)
        self.assertIn("¿En qué barrio estás?", r)
        self.assertIsInstance(r, whatsapp.ConLista)
        self.assertTrue(all(f["id"].startswith("lista:barrios:") for f in r.filas))
        self.assertLessEqual(len(r.filas), whatsapp.MAX_FILAS)
        self.assertLess(len(str(r)), 1000)  # nada de mandar 100 barrios en un solo mensaje

    def test_escribir_el_nombre_sin_tildes_lo_encuentra(self):
        hablar("fb-bus", "bu-2", HASTA_BARRIO)
        r = hablar("fb-bus", "bu-2", ["belalcazar"])
        self.assertIn("Entregamos en Belalcázar", r)

    def test_parte_del_nombre_muestra_opciones_en_orden(self):
        hablar("fb-bus", "bu-3", HASTA_BARRIO)
        r = hablar("fb-bus", "bu-3", ["san"])
        nombres = [f["title"] for f in r.filas if f["id"].startswith("lista:zona:")]
        self.assertEqual(nombres, sorted(nombres))
        self.assertIn("San Fernando", nombres)
        self.assertIn("Entregamos en San Fernando", hablar("fb-bus", "bu-3", ["san fer"]))

    def test_mal_escrito_sugiere_parecidos(self):
        hablar("fb-bus", "bu-4", HASTA_BARRIO)
        r = hablar("fb-bus", "bu-4", ["Champañag"])
        self.assertIn("No encontré", r)
        self.assertIn("Champagnat", [f["title"] for f in r.filas])

    def test_tocar_un_grupo_y_luego_un_barrio(self):
        r = hablar("fb-bus", "bu-5", HASTA_BARRIO)
        grupo = r.filas[1]["id"]
        lista = hablar("fb-bus", "bu-5", [grupo])
        barrio = next(f for f in lista.filas if f["id"].startswith("lista:zona:"))
        self.assertIn(f"Entregamos en {barrio['title']}", hablar("fb-bus", "bu-5", [barrio["id"]]))

    def test_toques_inventados_o_viejos_no_rompen_nada(self):
        hablar("fb-bus", "bu-6", HASTA_BARRIO)
        for raro in ("lista:zona:9999", "lista:barrios:99", "lista:zona"):
            self.assertIn("¿En qué barrio estás?", hablar("fb-bus", "bu-6", [raro]))
        self.assertIn("Barrios con", hablar("fb-bus", "bu-6", ["lista:barrios:1:50"]))  # página de más: da la vuelta
        self.assertEqual(db.cargar_sesion("fb-bus", "bu-6")["estado"], "ZONA")
        hablar("fb-bus", "bu-7", ["hola", "1", "1"])  # una lista de barrios vieja mientras elige productos
        self.assertIn("Esa lista ya pasó", hablar("fb-bus", "bu-7", [f"lista:zona:{num('Centro')}"]))

    def test_nota_y_hora_de_cierre(self):
        hablar("fb-bus", "bu-8", HASTA_BARRIO)
        self.assertIn("Algunas direcciones pagan $3.000", hablar("fb-bus", "bu-8", ["santa elena"]))
        noche = datetime(2026, 10, 23, 20, 30, tzinfo=Z)
        hablar("fb-bus", "bu-9", HASTA_BARRIO, noche)
        self.assertIn("ahí entregamos solo hasta las 20:00", hablar("fb-bus", "bu-9", ["sucre"], noche))

    def test_lista_de_grupos_cubre_todos_los_barrios_en_orden(self):
        todos = [n for _, nums in zonas.grupos(self.n) for n in nums]
        self.assertEqual(sorted(todos), sorted(self.n["zonas"]))
        nombres = [zonas.normalizar(self.n["zonas"][n]["nombre"]) for n in todos]
        self.assertEqual(nombres, sorted(nombres))


class TestComandosPorNombre(unittest.TestCase):
    def setUp(self):
        self.n = crear_negocio("fb-com")

    def manejar(self, texto):
        return dueno.manejar("fb-com", config.NEGOCIOS["fb-com"], texto, VIERNES_7PM)[0]

    def test_cerrar_y_abrir_por_nombre(self):
        self.assertIn("no envío a *Tequendama*", self.manejar("cerrar zona tequendama"))
        self.assertIn(f"zona:{num('Tequendama')}", db.cierres_vigentes("fb-com"))
        self.assertIn("vuelvo a enviar a *Tequendama*", self.manejar("abrir zona Tequendama"))
        self.assertEqual(db.cierres_vigentes("fb-com"), {})

    def test_nombre_ambiguo_no_cierra_ninguno(self):
        r = self.manejar("cerrar zona san")
        self.assertIn("Hay varios barrios", r)
        self.assertEqual(db.cierres_vigentes("fb-com"), {})
        self.assertIn("¿Quisiste decir *Champagnat*?", self.manejar("cerrar zona champañag"))

    def test_barrios_con_horario(self):
        r = self.manejar("zonas con horario")
        self.assertIn("San Benito: hasta las 21:00", r)
        self.assertIn("Sucre: hasta las 20:00", r)
        self.assertIn("cerré los 2 barrios con horario", self.manejar("cerrar zonas con horario"))
        self.assertEqual(len(db.cierres_vigentes("fb-com")), 2)
        self.assertIn("abrí los 2", self.manejar("abrir zonas con horario"))
        self.assertEqual(db.cierres_vigentes("fb-com"), {})

    def test_cambiar_y_quitar_la_hora_de_cierre(self):
        self.assertIn("se cierra sola todos los días a las 21:30", self.manejar("horario zona sucre hasta 21:30"))
        self.assertEqual(tuple(config.NEGOCIOS["fb-com"]["zonas"][num("Sucre")]["horario"]), ("00:00", "21:30"))
        self.manejar("quitar horario zona sucre")
        self.assertNotIn("horario", config.NEGOCIOS["fb-com"]["zonas"][num("Sucre")])
        self.assertIn("No entendí la hora", self.manejar("horario zona sucre hasta 25:00"))

    def test_zonas_con_muchos_barrios_muestra_solo_los_cerrados(self):
        self.manejar("cerrar zona centro")
        r = self.manejar("zonas")
        self.assertIn("🚫", r)
        self.assertIn("Centro", r)
        self.assertNotIn("Acacias", r)  # los abiertos no se listan uno por uno

    def test_todos_piden_pin(self):
        for c in ("cerrar zona sucre", "abrir zona sucre", "zonas con horario", "cerrar zonas con horario",
                  "abrir zonas con horario", "horario zona sucre hasta 21:30", "quitar horario zona sucre"):
            self.assertTrue(dueno.es_comando(c), c)


class TestPanel(unittest.TestCase):
    def setUp(self):
        self.n = crear_negocio("fb-pan")
        db.guardar_clave_panel("fb-pan", generate_password_hash(CLAVE))
        with db.db() as con:
            con.execute("DELETE FROM intentos_panel")
        self.c = crear_app().test_client()
        self.c.get("/panel/entrar")
        with self.c.session_transaction() as s:
            csrf = s["csrf"]
        self.c.post("/panel/entrar", data={"negocio": "fb-pan", "clave": CLAVE, "csrf": csrf})
        with self.c.session_transaction() as s:
            self.csrf = s["csrf"]

    def test_cerrar_desde_la_lista_desplegable(self):
        self.assertIn("Cerrar 1 hora", self.c.get("/panel/").get_data(as_text=True))
        r = self.c.post("/panel/zonas/cerrar", data={"csrf": self.csrf, "num": str(num("Sucre")), "duracion": "1h"},
                        follow_redirects=True)
        self.assertIn("no envío a Sucre hasta las", r.get_data(as_text=True))
        self.assertEqual(self.c.post("/panel/zonas/cerrar", data={"csrf": self.csrf, "num": "abc"}).status_code, 400)
        self.assertEqual(self.c.post("/panel/zonas/cerrar", data={"csrf": self.csrf, "num": "999"}).status_code, 404)

    def test_nota_y_sticker_se_validan(self):
        datos = {"csrf": self.csrf, "nombre": "Prueba", "efectivo": "on", "minutos_expira": "30"}
        for d in range(7):
            datos.update({f"abre_{d}": "11:00", f"cierra_{d}": "22:00"})
        for n, z in self.n["zonas"].items():
            datos.update({f"zona_nombre_{n}": z["nombre"], f"zona_costo_{n}": "4000", f"zona_minimo_{n}": "0"})
        datos[f"zona_nota_{num('Colón')}"] = "Paga en nequi.com.co"
        r = self.c.post("/panel/negocio", data=datos, follow_redirects=True).get_data(as_text=True)
        self.assertIn("Colón: revisa", r)
        datos[f"zona_nota_{num('Colón')}"] = "Unidades residenciales: $3.000"
        datos["sticker"] = "http://inseguro.com/a.webp"
        r = self.c.post("/panel/negocio", data=datos, follow_redirects=True).get_data(as_text=True)
        self.assertIn("El sticker debe ser un link https", r)
        datos["sticker"] = "https://ejemplo.com/hola.webp"
        self.c.post("/panel/negocio", data=datos)
        n = config.NEGOCIOS["fb-pan"]
        self.assertEqual(n["sticker"], "https://ejemplo.com/hola.webp")
        self.assertEqual(n["zonas"][num("Colón")]["nota"], "Unidades residenciales: $3.000")


if __name__ == "__main__":
    unittest.main()
