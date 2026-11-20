"""Pruebas de la opción 3 de pago: tarjeta (datáfono) o QR / Bre-B al recibir, sin pasarela en línea."""
import unittest
from unittest import mock

from werkzeug.security import generate_password_hash

from app import crear_app
from bot import config, db, dueno, flujo, negocios, pagos
from tests.test_flujo import VIERNES_7PM

CLAVE = "clave-larga-de-prueba-pago-al-recibir"


def crear_negocio(negocio_id, **pagos_activos):
    n = negocios.plantilla(f"Prueba {negocio_id}", negocio_id)
    n["dueno_telefono"] = None
    n["menu"] = {1: {"nombre": "Pizza Mediana", "precio": 40000}}
    n["pagos"] = pagos_activos or {"efectivo": True, "tarjeta_entrega": True, "qr_entrega": True}
    n["recoger"] = {"activo": True, "direccion": "Calle 85 #12-34", "tiempo": "20 minutos"}
    negocios.guardar(negocio_id, n)
    return config.NEGOCIOS[negocio_id]


def hablar(negocio_id, telefono, mensajes):
    r = None
    for m in mensajes:
        r = flujo.handle_message(negocio_id, telefono, m, VIERNES_7PM)
    return str(r)


def pedido_de(telefono):
    with db.db() as con:
        return con.execute("SELECT * FROM pedidos WHERE telefono=? ORDER BY id DESC LIMIT 1", (telefono,)).fetchone()


HASTA_PAGO = ["hola", "1", "1", "1", "0", "Ana", "1", "Calle 10 #5-20"]  # domicilio, 1 pizza, zona Centro


class TestPagoAlRecibir(unittest.TestCase):
    def setUp(self):
        self.n = crear_negocio("pr-pago")

    def test_aparecen_las_opciones_y_no_hay_link_de_wompi(self):
        r = hablar("pr-pago", "pa-1", HASTA_PAGO)
        self.assertIn("1. Efectivo", r)
        self.assertIn("2. Tarjeta al recibir (datáfono)", r)
        self.assertIn("3. QR o Bre-B al recibir", r)
        self.assertNotIn("Link de pago", r)
        self.assertEqual(pagos.metodos_pago(self.n), ["efectivo", "tarjeta_entrega", "qr_entrega"])

    def test_tarjeta_se_confirma_de_una_vez_y_avisa_al_dueno_que_lleve_datafono(self):
        r = hablar("pr-pago", "pa-2", HASTA_PAGO + ["2"])
        self.assertIn("💳 Tarjeta al recibir (datáfono)", r)
        self.assertNotIn("¿Con cuánto vas a pagar?", r)  # eso es solo para efectivo
        with mock.patch("bot.notificaciones._avisar") as avisar:
            r = hablar("pr-pago", "pa-2", ["si"])
        self.assertIn("Pagas $43.000 con tarjeta al recibirlo", r)
        self.assertIn("Nunca te pediremos datos de tu tarjeta", r)
        self.assertIn("LLEVAR DATÁFONO: cobrar $43.000", avisar.call_args.args[1])
        p = pedido_de("pa-2")
        self.assertEqual((p["metodo_pago"], p["estado_pago"]), ("tarjeta_entrega", "CONTRA_ENTREGA"))

    def test_qr_le_recuerda_al_dueno_que_un_pantallazo_no_vale(self):
        with mock.patch("bot.notificaciones._avisar") as avisar:
            r = hablar("pr-pago", "pa-3", HASTA_PAGO + ["3", "si"])
        self.assertIn("con QR o Bre-B desde la app de tu banco al recibirlo", r)
        self.assertIn("un pantallazo no vale", avisar.call_args.args[1])

    def test_al_salir_el_cliente_sabe_que_tener_listo(self):
        hablar("pr-pago", "pa-4", HASTA_PAGO + ["2", "si"])
        _, avisos = dueno.manejar("pr-pago", self.n, f"salio {pedido_de('pa-4')['id']}")
        self.assertIn("Ten lista tu tarjeta para pagar $43.000", avisos[0][1])
        hablar("pr-pago", "pa-5", HASTA_PAGO + ["3", "si"])
        _, avisos = dueno.manejar("pr-pago", self.n, f"salio {pedido_de('pa-5')['id']}")
        self.assertIn("Ten lista la app de tu banco", avisos[0][1])

    def test_recoger_y_pagar_con_tarjeta_en_la_caja(self):
        with mock.patch("bot.notificaciones._avisar") as avisar:
            r = hablar("pr-pago", "pa-6", ["hola", "2", "1", "1", "0", "Ana", "2", "si"])
        self.assertIn("Pagas $40.000 con tarjeta al recogerlo", r)
        self.assertIn("COBRAR $40.000 CON TARJETA EN LA CAJA", avisar.call_args.args[1])
        _, avisos = dueno.manejar("pr-pago", self.n, f"listo {pedido_de('pa-6')['id']}")
        self.assertIn("con tarjeta", avisos[0][1])

    def test_el_resumen_de_ventas_separa_por_forma_de_pago(self):
        hablar("pr-pago", "pa-7", HASTA_PAGO + ["2", "si"])
        hablar("pr-pago", "pa-8", HASTA_PAGO + ["3", "si"])
        r, _ = dueno.manejar("pr-pago", self.n, "resumen", VIERNES_7PM)
        self.assertIn("Tarjeta al recibir (datáfono)", r)
        self.assertIn("QR o Bre-B al recibir", r)

    def test_el_bot_nunca_pide_ni_acepta_numeros_de_tarjeta(self):
        """Si alguien escribe un número de tarjeta como "nota", el bot no lo pide ni lo necesita: cualquier texto
        de ese paso es una nota para la cocina. Se comprueba que el mensaje del bot jamás pide la tarjeta."""
        textos_del_bot = [hablar("pr-pago", "pa-9", [m]) for m in HASTA_PAGO + ["2"]]
        for texto in textos_del_bot:
            self.assertNotRegex(texto.lower(), r"n[uú]mero de (tu )?tarjeta|cvv|fecha de vencimiento")

    def test_un_numero_de_tarjeta_en_la_nota_se_rechaza_y_no_llega_a_nadie(self):
        hablar("pr-pago", "pa-10", HASTA_PAGO + ["2"])
        with mock.patch("bot.notificaciones._avisar") as avisar:
            r = hablar("pr-pago", "pa-10", ["cóbrenme a la tarjeta 4111 1111 1111 1111"])
            self.assertIn("Parece que escribiste un número de tarjeta", r)
            hablar("pr-pago", "pa-10", ["si"])
        self.assertIsNone(pedido_de("pa-10")["notas"])           # no quedó guardada
        self.assertNotIn("4111", avisar.call_args.args[1])        # ni le llegó al dueño
        r = hablar("pr-pago", "pa-11", ["hola", "1", "1", "1", "0", "4111111111111111"])  # ni como nombre
        self.assertIn("Parece que escribiste un número de tarjeta", r)
        self.assertNotIn("Parece", hablar("pr-pago", "pa-12", HASTA_PAGO[:-1] + ["Calle 10 #5-20 tel 3001234567"]))

    def test_solo_las_formas_que_el_dueno_activa(self):
        n = crear_negocio("pr-solo", efectivo=True, qr_entrega=True)
        self.assertEqual(pagos.metodos_pago(n), ["efectivo", "qr_entrega"])


class TestPanel(unittest.TestCase):
    def test_se_activan_desde_el_panel(self):
        crear_negocio("pr-panel", efectivo=True)
        db.guardar_clave_panel("pr-panel", generate_password_hash(CLAVE))
        with db.db() as con:
            con.execute("DELETE FROM intentos_panel")
        c = crear_app().test_client()
        c.get("/panel/entrar")
        with c.session_transaction() as s:
            csrf = s["csrf"]
        c.post("/panel/entrar", data={"negocio": "pr-panel", "clave": CLAVE, "csrf": csrf})
        with c.session_transaction() as s:
            csrf = s["csrf"]
        datos = {"csrf": csrf, "nombre": "Prueba", "tarjeta_entrega": "on", "qr_entrega": "on", "minutos_expira": "30",
                 "zona_nombre_1": "Centro", "zona_costo_1": "3000", "zona_minimo_1": "15000"}
        for d in range(7):
            datos.update({f"abre_{d}": "11:00", f"cierra_{d}": "22:00"})
        c.post("/panel/negocio", data=datos)
        self.assertEqual(pagos.metodos_pago(config.NEGOCIOS["pr-panel"]), ["tarjeta_entrega", "qr_entrega"])
        sin_nada = {**datos, "tarjeta_entrega": "", "qr_entrega": ""}
        r = c.post("/panel/negocio", data=sin_nada, follow_redirects=True)
        self.assertIn("al menos una forma de pago", r.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
