"""Pruebas de: domicilio cobrado por distancia (ubicación de WhatsApp) y cierre de zonas por comando u horario."""
import unittest
from datetime import datetime
from unittest import mock

from werkzeug.security import generate_password_hash

from app import crear_app
from bot import calculos, config, db, dueno, flujo, negocios, zonas
from tests.test_flujo import VIERNES_7PM, Z

CLAVE = "clave-larga-de-prueba-zonas"
LOCAL = "4.668000,-74.070000"
CERCA = (4.6533, -74.0836)      # a 2,9 km "por calle" del local
LEJOS = (4.7600, -74.0300)      # a más de 6 km


def crear_negocio(negocio_id, **cambios):
    n = negocios.plantilla(f"Prueba {negocio_id}", negocio_id)
    n["dueno_telefono"] = None
    n["menu"] = {1: {"nombre": "Hamburguesa", "precio": 20000}}
    n["zonas"] = {1: {"nombre": "Centro", "costo": 3000, "minimo": 15000},
                  2: {"nombre": "Norte", "costo": 4000, "minimo": 15000},
                  3: {"nombre": "Usaquén", "costo": 7000, "minimo": 15000, "horario": ("11:00", "21:00")}}
    n["ubicacion_local"] = LOCAL
    n["tarifas_km"] = [{"hasta": 2.0, "costo": 3000, "minimo": 15000},
                       {"hasta": 4.0, "costo": 6000, "minimo": 15000},
                       {"hasta": 6.0, "costo": 9000, "minimo": 50000}]
    n.update(cambios)
    negocios.guardar(negocio_id, n)
    with db.db() as con:
        con.execute("DELETE FROM cierres WHERE negocio_id=?", (negocio_id,))
    return config.NEGOCIOS[negocio_id]


def hablar(negocio_id, telefono, mensajes, ahora=VIERNES_7PM):
    r = None
    for m in mensajes:
        r = flujo.handle_message(negocio_id, telefono, m, ahora)
    return str(r)


def ubicacion(negocio_id, telefono, punto, direccion=None, ahora=VIERNES_7PM):
    with mock.patch("bot.horario.ahora_en", return_value=ahora):
        return str(flujo.recibir_ubicacion(negocio_id, telefono, *punto, direccion))


def pedido_de(telefono):
    with db.db() as con:
        return con.execute("SELECT * FROM pedidos WHERE telefono=? ORDER BY id DESC LIMIT 1", (telefono,)).fetchone()


HASTA_ZONA = ["hola", "1", "1", "0", "Ana"]  # deja al cliente en la pregunta de la zona


class TestCalculos(unittest.TestCase):
    def test_distancia_y_tramos(self):
        self.assertEqual(calculos.distancia_km(CERCA, CERCA), 0.0)
        self.assertEqual(calculos.distancia_km(calculos.leer_ubicacion(LOCAL), CERCA), 2.9)
        n = {"tarifas_km": [{"hasta": 4.0, "costo": 6000, "minimo": 0}, {"hasta": 2.0, "costo": 3000, "minimo": 0}]}
        self.assertEqual(calculos.tramo_km(n, 1.5)["costo"], 3000)   # ordena aunque el dueño los ponga al revés
        self.assertEqual(calculos.tramo_km(n, 4.0)["costo"], 6000)
        self.assertIsNone(calculos.tramo_km(n, 4.1))

    def test_coordenadas_invalidas(self):
        for mala in ("", "abc", "91,0", "0,181", "1,2,3", None):
            self.assertIsNone(calculos.leer_ubicacion(mala))

    def test_rangos_de_hora(self):
        noche = datetime(2026, 10, 23, 23, 30, tzinfo=Z)
        self.assertTrue(zonas.en_rango(("22:00", "02:00"), noche))          # pasa la medianoche
        self.assertTrue(zonas.en_rango(("22:00", "02:00"), noche.replace(hour=1)))
        self.assertFalse(zonas.en_rango(("22:00", "02:00"), noche.replace(hour=3)))
        self.assertFalse(zonas.en_rango(("11:00", "21:00"), noche))
        self.assertTrue(zonas.en_rango(("00:00", "00:00"), noche))          # todo el día


class TestPorDistancia(unittest.TestCase):
    def setUp(self):
        self.n = crear_negocio("fz-gps")

    def test_cobra_por_la_distancia_y_queda_en_el_pedido(self):
        r = hablar("fz-gps", "gp-1", HASTA_ZONA)
        self.assertIn("manda tu *Ubicación*", r)
        r = ubicacion("fz-gps", "gp-1", CERCA)
        self.assertIn("Estás a 2,9 km del local: domicilio *$6.000*", r)
        r = hablar("fz-gps", "gp-1", ["Calle 45 #12-30 apto 301", "1", "exacto"])
        self.assertIn("Domicilio (A 2,9 km): $6.000", r)
        self.assertIn("Total: $26.000", r)
        hablar("fz-gps", "gp-1", ["si"])
        p = pedido_de("gp-1")
        self.assertEqual((p["zona"], p["km"], p["total"]), ("A 2,9 km", 2.9, 26000))

    def test_si_whatsapp_manda_la_direccion_salta_a_pagar(self):
        hablar("fz-gps", "gp-2", HASTA_ZONA)
        r = ubicacion("fz-gps", "gp-2", CERCA, "Edificio Torre 5, Calle 45 #12-30")
        self.assertIn("¿Cómo prefieres pagar?", r)

    def test_fuera_de_cobertura(self):
        hablar("fz-gps", "gp-3", HASTA_ZONA)
        r = ubicacion("fz-gps", "gp-3", LEJOS)
        self.assertIn("solo llegamos hasta 6 km", r)
        self.assertEqual(db.cargar_sesion("fz-gps", "gp-3")["estado"], "ZONA")  # puede elegir barrio

    def test_minimo_del_tramo(self):
        negocios.guardar("fz-gps", {**self.n, "tarifas_km": [{"hasta": 4.0, "costo": 6000, "minimo": 50000}]})
        hablar("fz-gps", "gp-4", HASTA_ZONA)
        r = ubicacion("fz-gps", "gp-4", CERCA)
        self.assertIn("el pedido mínimo es $50.000 y llevas $20.000", r)

    def test_cambiar_la_ubicacion_al_final_cambia_el_precio(self):
        hablar("fz-gps", "gp-5", HASTA_ZONA)
        ubicacion("fz-gps", "gp-5", CERCA)
        hablar("fz-gps", "gp-5", ["Calle 45 #12-30", "1", "exacto"])
        r = ubicacion("fz-gps", "gp-5", (4.6690, -74.0710))  # ahora a 0,2 km
        self.assertIn("domicilio *$3.000*", r)
        self.assertIn("Total: $23.000", r)

    def test_si_el_total_sube_despues_de_decir_con_cuanto_paga_vuelve_a_preguntar(self):
        hablar("fz-gps", "gp-11", HASTA_ZONA)
        ubicacion("fz-gps", "gp-11", (4.6690, -74.0710))           # a 0,2 km: $3.000
        hablar("fz-gps", "gp-11", ["Calle 45 #12-30", "1", "exacto"])  # dijo que paga exacto $23.000
        ubicacion("fz-gps", "gp-11", CERCA)                         # ahora a 2,9 km: $6.000
        r = hablar("fz-gps", "gp-11", ["si"])
        self.assertIn("El total cambió: ahora es *$26.000*", r)
        self.assertIsNone(pedido_de("gp-11"))
        hablar("fz-gps", "gp-11", ["30000", "si"])
        self.assertEqual(pedido_de("gp-11")["total"], 26000)

    def test_el_precio_sale_siempre_de_la_tabla_actual(self):
        hablar("fz-gps", "gp-6", HASTA_ZONA)
        ubicacion("fz-gps", "gp-6", CERCA)
        hablar("fz-gps", "gp-6", ["Calle 45 #12-30", "1", "exacto"])
        negocios.guardar("fz-gps", {**self.n, "tarifas_km": [{"hasta": 5.0, "costo": 8000, "minimo": 0}]})
        self.assertIn("Total: $28.000", hablar("fz-gps", "gp-6", ["sin cebolla"]))  # subió el precio
        negocios.guardar("fz-gps", {**self.n, "tarifas_km": []})  # quitó el cobro por distancia
        self.assertIn("Las zonas de entrega cambiaron", hablar("fz-gps", "gp-6", ["si"]))
        self.assertIsNone(pedido_de("gp-6"))

    def test_sin_ubicacion_del_local_no_se_cobra_por_distancia(self):
        crear_negocio("fz-sin", ubicacion_local=None)
        self.assertNotIn("Ubicación*", hablar("fz-sin", "gp-7", HASTA_ZONA))
        hablar("fz-sin", "gp-7", [])
        r = ubicacion("fz-sin", "gp-7", CERCA)
        self.assertNotIn("Estás a", r)

    def test_barrio_mas_barato_que_su_ubicacion_avisa_al_dueno(self):
        hablar("fz-gps", "gp-8", HASTA_ZONA + ["1", "Calle 45 #12-30"])  # eligió Centro ($3.000)
        ubicacion("fz-gps", "gp-8", CERCA)  # pero queda a 2,9 km ($6.000 por distancia)
        with mock.patch("bot.notificaciones._avisar") as avisar:
            hablar("fz-gps", "gp-8", ["1", "exacto", "si"])
        texto = avisar.call_args.args[1]
        self.assertIn("2,9 km del local", texto)
        self.assertIn("OJO: eligió Centro ($3.000)", texto)
        self.assertEqual(pedido_de("gp-8")["total"], 23000)  # se cobra lo del barrio: el dueño decide

    def test_repetir_vuelve_a_calcular_la_distancia(self):
        hablar("fz-gps", "gp-9", HASTA_ZONA)
        ubicacion("fz-gps", "gp-9", CERCA)
        hablar("fz-gps", "gp-9", ["Calle 45 #12-30", "1", "exacto", "si"])
        dueno.manejar("fz-gps", self.n, f"entregado {pedido_de('gp-9')['id']}")
        r = hablar("fz-gps", "gp-9", ["hola", "repetir"])
        self.assertIn("¿Lo enviamos a la misma dirección?", r)
        self.assertIn("A 2,9 km", r)

    def test_borrar_datos_borra_la_distancia(self):
        hablar("fz-gps", "gp-10", HASTA_ZONA)
        ubicacion("fz-gps", "gp-10", CERCA)
        hablar("fz-gps", "gp-10", ["Calle 45 #12-30", "1", "exacto", "si"])
        with db.db() as con:
            con.execute("UPDATE pedidos SET creado=? WHERE telefono='gp-10'", (db.hace_utc(days=2),))
        hablar("fz-gps", "gp-10", ["borrar mis datos", "BORRAR"])
        with db.db() as con:
            fila = con.execute("SELECT * FROM pedidos WHERE negocio_id='fz-gps' ORDER BY id DESC").fetchone()
        self.assertEqual((fila["ubicacion"], fila["km"]), (None, None))


class TestCierres(unittest.TestCase):
    def setUp(self):
        self.n = crear_negocio("fz-cie")

    def test_cerrar_y_abrir_una_zona(self):
        r, _ = dueno.manejar("fz-cie", self.n, "cerrar zona 2", VIERNES_7PM)
        self.assertIn("no envío a *Norte*", r)
        r = hablar("fz-cie", "ci-1", HASTA_ZONA)
        self.assertIn("~Norte~ - no disponible: no estamos enviando ahí por ahora", r)
        self.assertIn("Norte: no estamos enviando ahí", hablar("fz-cie", "ci-1", ["2"]))
        dueno.manejar("fz-cie", self.n, "abrir zona 2", VIERNES_7PM)
        self.assertIn("Entregamos en Norte", hablar("fz-cie", "ci-1", ["2"]))

    def test_cerrar_hasta_una_hora_y_se_abre_sola(self):
        r, _ = dueno.manejar("fz-cie", self.n, "cerrar zona 2 hasta 10 pm")  # con la hora real
        self.assertIn("10:00 p. m.", r)
        self.assertIn("zona:2", db.cierres_vigentes("fz-cie"))
        with db.db() as con:  # ya pasó la hora
            con.execute("UPDATE cierres SET hasta=? WHERE negocio_id='fz-cie'", (db.hace_utc(minutes=1),))
        self.assertNotIn("zona:2", db.cierres_vigentes("fz-cie"))

    def test_hora_mal_escrita_o_zona_que_no_existe(self):
        self.assertIn("No entendí la hora", dueno.manejar("fz-cie", self.n, "cerrar zona 2 hasta 25:00")[0])
        self.assertIn("No hay zona 9", dueno.manejar("fz-cie", self.n, "cerrar zona 9")[0])
        self.assertEqual(db.cierres_vigentes("fz-cie"), {})

    def test_horario_de_entrega_de_la_zona(self):
        noche = datetime(2026, 10, 23, 21, 30, tzinfo=Z)  # Usaquén entrega hasta las 21:00
        r = hablar("fz-cie", "ci-2", HASTA_ZONA, noche)
        self.assertIn("~Usaquén~ - no disponible: ahí solo entregamos de 11:00 a 21:00", r)
        self.assertIn("Usaquén: ahí solo entregamos", hablar("fz-cie", "ci-2", ["3"], noche))

    def test_si_se_cierra_mientras_pide_no_se_crea_el_pedido(self):
        hablar("fz-cie", "ci-3", HASTA_ZONA + ["2", "Calle 10 #5-20", "1", "exacto"])
        dueno.manejar("fz-cie", self.n, "cerrar zona 2", VIERNES_7PM)
        r = hablar("fz-cie", "ci-3", ["si"])
        self.assertIn("no estamos enviando ahí", r)
        self.assertIsNone(pedido_de("ci-3"))
        self.assertEqual(db.cargar_sesion("fz-cie", "ci-3")["estado"], "ZONA")

    def test_programado_a_una_hora_en_que_la_zona_no_entrega(self):
        hablar("fz-cie", "ci-4", HASTA_ZONA + ["3", "Calle 10 #5-20", "1", "exacto", "programar 9:30 pm"])
        self.assertIn("ahí solo entregamos de 11:00 a 21:00", hablar("fz-cie", "ci-4", ["si"]))
        self.assertIsNone(pedido_de("ci-4"))

    def test_limite_de_km(self):
        r, _ = dueno.manejar("fz-cie", self.n, "límite 2 km", VIERNES_7PM)
        self.assertIn("solo envío hasta *2 km*", r)
        hablar("fz-cie", "ci-5", HASTA_ZONA)
        self.assertIn("por ahora solo entregamos hasta 2 km", ubicacion("fz-cie", "ci-5", CERCA))
        dueno.manejar("fz-cie", self.n, "quitar limite", VIERNES_7PM)
        self.assertIn("Estás a 2,9 km", ubicacion("fz-cie", "ci-5", CERCA))
        self.assertIn("entre 0,5 y 50 km", dueno.manejar("fz-cie", self.n, "limite 99 km")[0])

    def test_puede_cambiar_a_recoger(self):
        crear_negocio("fz-rec", recoger={"activo": True, "direccion": "Calle 85", "tiempo": "20 minutos"})
        r = hablar("fz-rec", "ci-6", ["hola", "1"] + HASTA_ZONA[1:])
        self.assertIn("escribe *recoger*", r)
        self.assertIn("Lo recoges en el local", hablar("fz-rec", "ci-6", ["recoger"]))

    def test_los_comandos_piden_pin(self):
        for comando in ("cerrar zona 2", "cerrar zona 2 hasta 22:00", "abrir zona 2", "limite 3 km", "quitar limite",
                        "zonas"):
            self.assertTrue(dueno.es_comando(comando), comando)

    def test_estado_de_las_zonas(self):
        dueno.manejar("fz-cie", self.n, "cerrar zona 1", VIERNES_7PM)
        r, _ = dueno.manejar("fz-cie", self.n, "zonas", VIERNES_7PM)
        self.assertIn("1. Centro: 🚫", r)
        self.assertIn("2. Norte: ✅ abierta", r)
        self.assertIn("Por distancia: hasta 2 km $3.000", r)


class TestPanelZonas(unittest.TestCase):
    def setUp(self):
        self.n = crear_negocio("fz-pan")
        crear_negocio("fz-pan-otro")
        db.guardar_clave_panel("fz-pan", generate_password_hash(CLAVE))
        with db.db() as con:
            con.execute("DELETE FROM intentos_panel")
        self.c = crear_app().test_client()
        self.c.get("/panel/entrar")
        with self.c.session_transaction() as s:
            csrf = s["csrf"]
        self.c.post("/panel/entrar", data={"negocio": "fz-pan", "clave": CLAVE, "csrf": csrf})
        with self.c.session_transaction() as s:
            self.csrf = s["csrf"]

    def formulario(self, **cambios):
        datos = {"csrf": self.csrf, "nombre": "Prueba", "efectivo": "on", "minutos_expira": "30",
                 "ubicacion_local": "4.668, -74.07"}
        for d in range(7):
            datos.update({f"abre_{d}": "11:00", f"cierra_{d}": "22:00"})
        for num, z in self.n["zonas"].items():
            datos.update({f"zona_nombre_{num}": z["nombre"], f"zona_costo_{num}": str(z["costo"]),
                          f"zona_minimo_{num}": str(z["minimo"])})
        datos.update(cambios)
        return self.c.post("/panel/negocio", data=datos, follow_redirects=True).get_data(as_text=True)

    def test_guarda_tarifas_y_horario_de_zona(self):
        self.formulario(tarifa_km_1="4", tarifa_costo_1="6000", tarifa_km_2="2,5", tarifa_costo_2="3000",
                        zona_desde_3="11:00", zona_hasta_3="21:00")
        n = config.NEGOCIOS["fz-pan"]
        self.assertEqual([t["hasta"] for t in n["tarifas_km"]], [2.5, 4.0])  # ordenadas
        self.assertEqual(n["ubicacion_local"], "4.668000,-74.070000")
        self.assertEqual(tuple(n["zonas"][3]["horario"]), ("11:00", "21:00"))

    def test_rechaza_datos_malos(self):
        antes = config.NEGOCIOS["fz-pan"]["tarifas_km"]
        for cambios in ({"tarifa_km_1": "0", "tarifa_costo_1": "1000"},
                        {"tarifa_km_1": "abc", "tarifa_costo_1": "1000"},
                        {"tarifa_km_1": "3", "tarifa_costo_1": "1000", "tarifa_km_2": "3", "tarifa_costo_2": "2000"},
                        {"ubicacion_local": "mi casa"},
                        {"ubicacion_local": "", "tarifa_km_1": "3", "tarifa_costo_1": "1000"},
                        {"zona_desde_1": "25:00", "zona_hasta_1": "26:00"}):
            pagina = self.formulario(**cambios)
            self.assertTrue("revisa" in pagina or "ubicación del local" in pagina.lower(), cambios)
            self.assertEqual(config.NEGOCIOS["fz-pan"]["tarifas_km"], antes)  # no se guardó nada

    def test_botones_de_cerrar_y_abrir(self):
        r = self.c.post("/panel/zonas/cerrar/2", data={"csrf": self.csrf, "duracion": "1h"}, follow_redirects=True)
        self.assertIn("no envío a Norte hasta las", r.get_data(as_text=True))
        self.assertIsNotNone(db.cierres_vigentes("fz-pan")["zona:2"]["hasta"])
        self.c.post("/panel/zonas/abrir/2", data={"csrf": self.csrf})
        self.assertEqual(db.cierres_vigentes("fz-pan"), {})
        self.assertEqual(self.c.post("/panel/zonas/cerrar/9", data={"csrf": self.csrf}).status_code, 404)
        self.assertEqual(self.c.post("/panel/zonas/cerrar/2", data={"csrf": self.csrf, "duracion": "99h"}).status_code, 400)
        self.assertEqual(self.c.post("/panel/zonas/abrir/x", data={"csrf": self.csrf}).status_code, 404)
        self.assertEqual(self.c.post("/panel/zonas/cerrar/2", data={}).status_code, 400)  # sin CSRF
        self.assertEqual(db.cierres_vigentes("fz-pan-otro"), {})  # el otro restaurante no se tocó


if __name__ == "__main__":
    unittest.main()
