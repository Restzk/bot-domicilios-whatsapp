"""Pruebas de las funciones para que el cliente vuelva y gaste más: adiciones, sugerencia, "repetir", seguimiento,
calificaciones, sellos, cupones, pedidos programados y reporte semanal. Cada una con sus pruebas de seguridad."""
import json
import unittest
from datetime import datetime
from unittest import mock

from werkzeug.security import generate_password_hash

from app import crear_app
from bot import config, db, dueno, flujo, negocios, tareas
from tests.test_flujo import VIERNES_7PM, Z

CLAVE = "clave-larga-de-prueba-fidelidad"


def crear_negocio(negocio_id, **cambios):
    """Un restaurante aparte, con una hamburguesa que tiene adiciones y una gaseosa."""
    n = negocios.plantilla(f"Prueba {negocio_id}", negocio_id)
    n["menu"] = {
        1: {"nombre": "Hamburguesa", "precio": 20000,
            "adiciones": [{"nombre": "Tocineta", "precio": 3000}, {"nombre": "Sin cebolla", "precio": 0}]},
        2: {"nombre": "Gaseosa", "precio": 4000},
    }
    n["dueno_telefono"] = None
    n.update(cambios)
    negocios.guardar(negocio_id, n)
    return config.NEGOCIOS[negocio_id]


def hablar(negocio_id, telefono, mensajes, ahora=VIERNES_7PM):
    r = None
    for m in mensajes:
        r = flujo.handle_message(negocio_id, telefono, m, ahora)
    return str(r)


def pedido_de(telefono):
    with db.db() as con:
        return con.execute("SELECT * FROM pedidos WHERE telefono=? ORDER BY id DESC LIMIT 1", (telefono,)).fetchone()


# Hamburguesa con tocineta (23.000) + domicilio Centro (3.000), en efectivo exacto
PEDIDO = ["hola", "1", "1", "1", "0", "Ana", "1", "Calle 10 #5-20", "1", "exacto"]


class TestAdiciones(unittest.TestCase):
    def setUp(self):
        self.n = crear_negocio("fx-adic")

    def test_la_adicion_suma_al_precio_y_queda_en_el_pedido(self):
        r = hablar("fx-adic", "ad-1", ["hola", "1", "2"])
        self.assertIn("aplica a tus 2 unidades", r)
        r = hablar("fx-adic", "ad-1", ["1,2", "0", "Ana", "1", "Calle 10 #5-20", "1", "exacto"])
        self.assertIn("2 x Hamburguesa (+ Tocineta, Sin cebolla) = $46.000", r)
        hablar("fx-adic", "ad-1", ["si"])
        p = pedido_de("ad-1")
        self.assertEqual(p["total"], 49000)
        item = json.loads(p["items"])[0]
        self.assertEqual([e["nombre"] for e in item["extras"]], ["Tocineta", "Sin cebolla"])

    def test_no_se_puede_elegir_una_adicion_que_no_existe(self):
        hablar("fx-adic", "ad-2", ["hola", "1", "1"])
        for malo in ("9", "1,9", "-1", "1.5"):
            self.assertIn("Esa opción no está", hablar("fx-adic", "ad-2", [malo]))
        self.assertIsNone(db.cargar_sesion("fx-adic", "ad-2").get("extras", {}).get("1"))

    def test_las_adiciones_se_eligen_tocando_la_lista(self):
        r = flujo.handle_message("fx-adic", "ad-t", "hola", VIERNES_7PM)
        r = hablar("fx-adic", "ad-t", ["1", "1"])
        self.assertIn("1. Tocineta", r)
        r = hablar("fx-adic", "ad-t", ["lista:adicion:1:1"])  # toca Tocineta
        self.assertIn("Agregué *Tocineta*", r)
        self.assertIn("1. ✅ Tocineta", r)
        self.assertIn("Quité *Tocineta*", hablar("fx-adic", "ad-t", ["lista:adicion:1:1"]))  # la toca otra vez
        hablar("fx-adic", "ad-t", ["lista:adicion:1:1", "lista:adicion:1:2"])
        self.assertIn("Agregado", hablar("fx-adic", "ad-t", ["lista:adiciones:1:listo"]))
        r = hablar("fx-adic", "ad-t", ["0", "Ana", "1", "Calle 10 #5-20", "1", "exacto"])
        self.assertIn("1 x Hamburguesa (+ Tocineta, Sin cebolla) = $23.000", r)

    def test_la_lista_de_adiciones_se_puede_tocar(self):
        from bot import textos
        menu = {1: {"nombre": "Papas", "precio": 8000,
                    "adiciones": [{"nombre": f"Salsa {i}", "precio": 500 * i} for i in range(1, 10)]}}
        lista = textos.texto_adiciones({"menu": menu}, 1, 1, [0])
        self.assertEqual(lista.boton, "Ver opciones")
        self.assertLessEqual(len(lista.filas), 10)  # el máximo que acepta WhatsApp, con Listo y Sin adiciones
        self.assertEqual(lista.filas[0]["title"], "✅ Salsa 1")
        # Con 9 adiciones (el máximo del panel) caben las 9 y "Listo"; "sin adiciones" se escribe con 0
        self.assertEqual([f["id"] for f in lista.filas[-2:]], ["lista:adicion:1:9", "lista:adiciones:1:listo"])
        corta = textos.texto_adiciones({"menu": {1: {**menu[1], "adiciones": menu[1]["adiciones"][:8]}}}, 1, 1, [])
        self.assertEqual([f["id"] for f in corta.filas[-2:]], ["lista:adiciones:1:listo", "lista:adiciones:1:nada"])

    def test_adiciones_incluidas_no_se_cobran(self):
        from bot.calculos import extras_elegidos, precio_unidad
        negocio = {"menu": {1: {"nombre": "Helado", "precio": 6000, "incluidas": 1,
                                "adiciones": [{"nombre": "Maní", "precio": 500}, {"nombre": "Chicles", "precio": 500}]}}}
        s = {"carrito": {1: 1}, "extras": {"1": [0, 1]}}
        self.assertEqual(precio_unidad(negocio, s, 1), 6500)  # el primer topping va incluido, el segundo vale 500
        self.assertEqual([e["nombre"] for e in extras_elegidos(negocio, s, 1)], ["Maní (incluido)", "Chicles"])
        self.assertEqual(precio_unidad(negocio, {**s, "extras": {"1": [1]}}, 1), 6000)

    def test_toques_falsos_o_de_listas_viejas_no_cambian_nada(self):
        hablar("fx-adic", "ad-v", ["hola", "1", "1"])
        # Otro producto (lista vieja o inventada), una adición que no existe, y fuera del paso de adiciones
        self.assertIn("Esa lista ya pasó", hablar("fx-adic", "ad-v", ["lista:adicion:2:1"]))
        self.assertIn("ya no está", hablar("fx-adic", "ad-v", ["lista:adicion:1:9"]))
        self.assertIsNone(db.cargar_sesion("fx-adic", "ad-v").get("extras", {}).get("1"))
        hablar("fx-adic", "ad-v", ["lista:adicion:1:1", "lista:adiciones:1:nada"])  # marca y luego "sin adiciones"
        self.assertIsNone(db.cargar_sesion("fx-adic", "ad-v").get("extras", {}).get("1"))
        hablar("fx-adic", "ad-v", ["0", "Ana"])
        self.assertIn("Esa lista ya pasó", hablar("fx-adic", "ad-v", ["lista:adicion:1:1"]))
        self.assertEqual(db.cargar_sesion("fx-adic", "ad-v")["estado"], "ZONA")

    def test_si_el_dueno_borra_la_adicion_deja_de_cobrarse(self):
        hablar("fx-adic", "ad-3", ["hola", "1", "1", "1", "0", "Ana", "1", "Calle 10 #5-20", "1"])
        menu = {**self.n["menu"], 1: {"nombre": "Hamburguesa", "precio": 20000}}  # ya sin adiciones
        negocios.guardar("fx-adic", {**self.n, "menu": menu})
        r = hablar("fx-adic", "ad-3", ["exacto"])
        self.assertIn("Total: $23.000", r)  # 20.000 + domicilio: la tocineta ya no se cobra

    def test_once_adiciones_van_en_dos_paginas(self):
        # Como las adiciones de pizza de Bambinos: 11, todas al mismo precio
        nombres = ["Queso", "Champiñones", "Cordero", "Pollo", "Pepperoni", "Jamón", "Salami", "Tocineta", "Cabano",
                   "Maíz", "Maduro"]
        menu = {**self.n["menu"], 1: {"nombre": "Pizza", "precio": 32000,
                                      "adiciones": [{"nombre": n, "precio": 8500} for n in nombres]}}
        negocios.guardar("fx-adic", {**self.n, "menu": menu})
        def tocar(*mensajes):  # la respuesta tal cual (hablar() la vuelve texto y se pierde la lista)
            for m in mensajes:
                r = flujo.handle_message("fx-adic", "ad-11", m, VIERNES_7PM)
            return r
        lista = tocar("hola", "1", "1")
        self.assertEqual([f["title"] for f in lista.filas][-2:], ["➡️ Ver más", "👍 Listo"])
        self.assertEqual(len(lista.filas), 10)
        segunda = tocar("lista:adiciones:1:pagina:2")
        self.assertEqual([f["title"] for f in segunda.filas][:3], ["Cabano", "Maíz", "Maduro"])
        marcada = tocar("lista:adicion:1:11")  # Maduro: sigue en la página 2
        self.assertIn("✅ Maduro", [f["title"] for f in marcada.filas])
        hablar("fx-adic", "ad-11", ["lista:adiciones:1:pagina:1", "lista:adicion:1:1", "lista:adiciones:1:listo"])
        self.assertEqual(db.cargar_sesion("fx-adic", "ad-11")["extras"]["1"], [0, 10])  # Queso y Maduro
        self.assertIn("11. Maduro +$8.500", str(lista))  # escribir "1,11" también sirve


class TestSugerencia(unittest.TestCase):
    def test_ofrece_una_vez_y_se_marca_como_sugerida(self):
        crear_negocio("fx-sug", sugerencia=2)
        r = hablar("fx-sug", "su-1", ["hola", "1", "1", "0", "0"])
        self.assertIn("¿le agregas *Gaseosa* por $4.000?", r)
        self.assertIn("A nombre de quién", hablar("fx-sug", "su-1", ["1"]))
        hablar("fx-sug", "su-1", ["Ana", "1", "Calle 10 #5-20", "1", "exacto", "si"])
        items = json.loads(pedido_de("su-1")["items"])
        self.assertTrue(next(it for it in items if it["nombre"] == "Gaseosa")["sugerido"])

    def test_ofrece_lo_que_le_falta_segun_lo_que_lleva(self):
        n = negocios.plantilla("Prueba fx-sug3", "fx-sug3")
        n["dueno_telefono"] = None
        n["menu"] = {
            1: {"nombre": "Hamburguesa", "precio": 20000, "categoria": "Hamburguesas"},
            2: {"nombre": "Papas", "precio": 8000, "categoria": "Acompañamientos"},
            3: {"nombre": "Gaseosa", "precio": 4000, "categoria": "Bebidas"},
            4: {"nombre": "Jugo", "precio": 6000, "categoria": "Bebidas"},
            5: {"nombre": "Brownie", "precio": 12000, "categoria": "Postres"},
        }
        n["sugerencias"] = [3, 5, 2]  # bebida, postre, acompañamiento
        negocios.guardar("fx-sug3", n)
        # Lleva hamburguesa, papas y un JUGO (otra bebida, no la sugerida): ya tiene bebida, así que el postre
        r = hablar("fx-sug3", "su-4", ["hola", "1", "1", "2", "1", "4", "1", "0"])
        self.assertIn("*Brownie*", r)
        # Solo lleva postre: la bebida
        self.assertIn("*Gaseosa*", hablar("fx-sug3", "su-5", ["hola", "5", "1", "0"]))
        # Solo hamburguesa: la primera de la lista (bebida); si está agotada, la siguiente (postre)
        self.assertIn("*Gaseosa*", hablar("fx-sug3", "su-6", ["hola", "1", "1", "0"]))
        db.marcar_agotado("fx-sug3", 3, True)
        self.assertIn("*Brownie*", hablar("fx-sug3", "su-7", ["hola", "1", "1", "0"]))
        # Ya lleva de todo: no se le ofrece nada
        db.marcar_agotado("fx-sug3", 3, False)
        r = hablar("fx-sug3", "su-8", ["hola", "1", "1", "2", "1", "3", "1", "5", "1", "0"])
        self.assertIn("A nombre de quién", r)

    def test_no_la_ofrece_si_ya_la_lleva_o_esta_agotada(self):
        crear_negocio("fx-sug2", sugerencia=2)
        r = hablar("fx-sug2", "su-2", ["hola", "2", "1", "0"])
        self.assertIn("A nombre de quién", r)
        db.marcar_agotado("fx-sug2", 2, True)
        self.assertIn("A nombre de quién", hablar("fx-sug2", "su-3", ["hola", "1", "1", "0", "0"]))


class TestRepetirYSeguimiento(unittest.TestCase):
    def test_repetir_usa_los_precios_de_hoy_y_la_misma_direccion(self):
        n = crear_negocio("fx-rep")
        hablar("fx-rep", "re-1", PEDIDO + ["si"])
        pedido = pedido_de("re-1")
        dueno.manejar("fx-rep", n, f"entregado {pedido['id']}")
        menu = {**n["menu"], 1: {**n["menu"][1], "precio": 25000}}  # subió el precio
        negocios.guardar("fx-rep", {**n, "menu": menu})
        r = hablar("fx-rep", "re-1", ["hola"])
        self.assertIn("Escribe *repetir*", r)
        self.assertIn("1 x Hamburguesa (+ Tocineta)", r)
        r = hablar("fx-rep", "re-1", ["repetir"])
        self.assertIn("¿Lo enviamos a la misma dirección?", r)
        self.assertIn("Calle 10 #5-20", r)
        hablar("fx-rep", "re-1", ["1", "1", "exacto", "si"])
        self.assertEqual(pedido_de("re-1")["total"], 31000)  # 25.000 + 3.000 de tocineta + 3.000: precio de HOY

    def test_repetir_sin_pedidos_anteriores_y_con_producto_agotado(self):
        crear_negocio("fx-rep2")
        self.assertNotIn("repetir", hablar("fx-rep2", "re-2", ["hola"]))
        self.assertIn("No encontré un pedido anterior", hablar("fx-rep2", "re-2", ["repetir"]))
        hablar("fx-rep2", "re-3", PEDIDO + ["si"])
        db.marcar_agotado("fx-rep2", 1, True)
        self.assertNotIn("Escribe *repetir*", hablar("fx-rep2", "re-3", ["hola"]))  # lo único que pidió se agotó

    def test_estado_solo_muestra_el_pedido_propio(self):
        n = crear_negocio("fx-est")
        hablar("fx-est", "es-1", PEDIDO + ["si"])
        r = hablar("fx-est", "es-1", ["estado"])
        self.assertIn("en preparación", r)
        self.assertIn("✅ Recibido", r)
        dueno.manejar("fx-est", n, f"salio {pedido_de('es-1')['id']}")
        self.assertIn("🛵 En camino", hablar("fx-est", "es-1", ["estado"]))
        self.assertIn("No tienes pedidos", hablar("fx-est", "es-otro", ["estado"]))  # otro teléfono no ve nada


class TestCalificacionYSellos(unittest.TestCase):
    def setUp(self):
        self.n = crear_negocio("fx-cal", sellos_meta=2, enlace_resenas="https://g.page/r/prueba/review")

    def entregar(self, telefono):
        hablar("fx-cal", telefono, PEDIDO + ["si"])
        pedido = pedido_de(telefono)
        return pedido, dueno.manejar("fx-cal", self.n, f"entregado {pedido['id']}")

    def test_buena_calificacion_recibe_el_link_de_resenas(self):
        _, (respuesta, avisos) = self.entregar("ca-1")
        self.assertIn("entregado", respuesta)
        self.assertIn("del *1* al *5*", avisos[0][1])
        self.assertIn("Llevas 1 de 2 sellos", avisos[0][1])
        r = hablar("fx-cal", "ca-1", ["5"])
        self.assertIn("https://g.page/r/prueba/review", r)
        # Ya calificó: otro número es un mensaje normal, no cambia la calificación
        hablar("fx-cal", "ca-1", ["1"])
        self.assertEqual([c["estrellas"] for c in db.calificaciones_desde("fx-cal", db.hace_utc(days=1))], [5])

    def test_mala_calificacion_pide_comentario_y_avisa_en_privado(self):
        pedido, _ = self.entregar("ca-2")
        with mock.patch("bot.notificaciones.calificacion_baja") as baja, \
                mock.patch("bot.notificaciones.comentario_cliente") as comentario:
            r = hablar("fx-cal", "ca-2", ["2"])
            self.assertIn("¿Qué podemos mejorar?", r)
            self.assertNotIn("g.page", r)  # a quien le fue mal no se le pide reseña pública
            self.assertIn("ya leyó tu comentario", hablar("fx-cal", "ca-2", ["llegó frío"]))
        baja.assert_called_once()
        comentario.assert_called_once_with(self.n, pedido["id"], "llegó frío")

    def test_nadie_califica_un_pedido_ajeno_ni_uno_sin_entregar(self):
        hablar("fx-cal", "ca-3", PEDIDO + ["si"])
        self.assertNotIn("Gracias por tus", hablar("fx-cal", "ca-3", ["5"]))  # sin entregar
        self.entregar("ca-4")
        self.assertNotIn("Gracias por tus", hablar("fx-cal", "ca-intruso", ["5"]))  # otro teléfono

    def test_un_sello_por_pedido_y_no_se_cancela_lo_entregado(self):
        pedido, _ = self.entregar("ca-5")
        r, _ = dueno.manejar("fx-cal", self.n, f"entregado {pedido['id']}")
        self.assertIn("ya estaba marcado", r)
        self.assertEqual(db.sellos("fx-cal", "ca-5"), 1)
        r, _ = dueno.manejar("fx-cal", self.n, f"cancelar {pedido['id']}")
        self.assertIn("no se puede cancelar", r)

    def test_al_completar_los_sellos_el_domicilio_es_gratis_una_vez(self):
        self.entregar("ca-6")
        self.entregar("ca-6")
        r = hablar("fx-cal", "ca-6", ["hola", "1", "1", "0", "0", "1"])  # ya compró: no repite nombre ni dirección
        self.assertIn("Este domicilio te sale *GRATIS*", r)
        self.assertIn("El total es $20.000", hablar("fx-cal", "ca-6", ["1"]))
        hablar("fx-cal", "ca-6", ["exacto", "si"])
        p = pedido_de("ca-6")
        self.assertEqual((p["total"], p["descuento"], p["premio_sellos"]), (20000, 3000, 2))
        self.assertEqual(db.sellos("fx-cal", "ca-6"), 0)  # se gastaron
        dueno.manejar("fx-cal", self.n, f"cancelar {p['id']}")
        self.assertEqual(db.sellos("fx-cal", "ca-6"), 2)  # pedido cancelado: los recupera
        db.devolver_beneficios()
        self.assertEqual(db.sellos("fx-cal", "ca-6"), 2)  # y solo una vez


class TestCupones(unittest.TestCase):
    def setUp(self):
        crear_negocio("fx-cup")
        with db.db() as con:
            con.execute("DELETE FROM cupones WHERE negocio_id='fx-cup'")
            con.execute("DELETE FROM intentos_panel WHERE clave LIKE 'cupon:%'")
        db.crear_cupon("fx-cup", "AMIGO10", "porcentaje", 10, 100, None)

    def test_aplica_el_descuento_sobre_los_productos(self):
        r = hablar("fx-cup", "cu-1", PEDIDO + ["cupon amigo10"])
        self.assertIn("Cupón AMIGO10: -$2.300", r)
        self.assertIn("Total: $23.700", r)
        hablar("fx-cup", "cu-1", ["si"])
        p = pedido_de("cu-1")
        self.assertEqual((p["total"], p["cupon"], p["descuento"]), (23700, "AMIGO10", 2300))

    def test_una_vez_por_cliente_aunque_borre_sus_datos(self):
        hablar("fx-cup", "cu-2", PEDIDO + ["cupon AMIGO10", "si"])
        self.assertIn("Ya usaste ese cupón", hablar("fx-cup", "cu-2", PEDIDO + ["cupon AMIGO10"]))
        with db.db() as con:  # que el pedido ya no esté activo, para poder borrar los datos
            con.execute("UPDATE pedidos SET creado=? WHERE telefono='cu-2'", (db.hace_utc(days=2),))
        hablar("fx-cup", "cu-2", ["hola", "borrar mis datos", "BORRAR"])
        self.assertIn("Ya usaste ese cupón", hablar("fx-cup", "cu-2", PEDIDO + ["cupon AMIGO10"]))

    def test_dos_clientes_a_la_vez_no_pasan_el_limite_de_usos(self):
        db.crear_cupon("fx-cup", "UNICO1", "valor", 5000, 1, None)
        hablar("fx-cup", "cu-3", PEDIDO + ["cupon UNICO1"])
        hablar("fx-cup", "cu-4", PEDIDO + ["cupon UNICO1"])  # los dos lo tienen aplicado antes de confirmar
        hablar("fx-cup", "cu-3", ["si"])
        r = hablar("fx-cup", "cu-4", ["si"])
        self.assertIn("ya no está disponible", r)
        self.assertIn("El total ahora es $26.000", r)  # se quitó y se le pide de nuevo con cuánto paga
        self.assertEqual([c["usos"] for c in db.cupones("fx-cup") if c["codigo"] == "UNICO1"], [1])

    def test_adivinar_codigos_se_bloquea(self):
        hablar("fx-cup", "cu-5", PEDIDO)
        for i in range(flujo.INTENTOS_MAX_CUPON):
            self.assertIn("no existe", hablar("fx-cup", "cu-5", [f"cupon PRUEBA{i}"]))
        self.assertIn("Demasiados cupones", hablar("fx-cup", "cu-5", ["cupon AMIGO10"]))  # ni el bueno pasa

    def test_vencido_desactivado_y_topes(self):
        db.crear_cupon("fx-cup", "VIEJO1", "porcentaje", 10, 10, db.hace_utc(days=1))
        db.crear_cupon("fx-cup", "GRANDE", "valor", 999999, 10, None)
        db.crear_cupon("fx-cup", "MITAD99", "porcentaje", 99, 10, None)  # el panel no deja, pero si llegara...
        self.assertIn("ya venció", hablar("fx-cup", "cu-6", PEDIDO + ["cupon VIEJO1"]))
        self.assertIn("Total: $3.000", hablar("fx-cup", "cu-6", ["cupon GRANDE"]))  # nunca negativo: solo domicilio
        self.assertIn("Total: $14.500", hablar("fx-cup", "cu-7", PEDIDO + ["cupon MITAD99"]))  # máximo 50 %
        db.desactivar_cupon("fx-cup", "AMIGO10")
        self.assertIn("no existe", hablar("fx-cup", "cu-8", PEDIDO + ["cupon AMIGO10"]))

    def test_link_vencido_devuelve_el_cupon(self):
        db.crear_cupon("fx-cup", "LINK1", "valor", 1000, 1, None)
        hablar("fx-cup", "cu-9", PEDIDO + ["cupon LINK1", "si"])
        with db.db() as con:
            con.execute("UPDATE pedidos SET estado_pago='EXPIRADO' WHERE telefono='cu-9'")
        db.devolver_beneficios()
        self.assertEqual([c["usos"] for c in db.cupones("fx-cup") if c["codigo"] == "LINK1"], [0])
        self.assertNotIn("Ya usaste", hablar("fx-cup", "cu-9", PEDIDO + ["cupon LINK1"]))


class TestPagoTardioConDescuento(unittest.TestCase):
    """El ataque: pagar con cupón, dejar que Wompi rechace (el cupón se devuelve), reintentar con el MISMO link y que
    se apruebe. Antes el cupón quedaba libre para usarlo otra vez; ahora se vuelve a gastar al aprobarse."""

    def setUp(self):
        crear_negocio("fx-tarde", pagos={"link": {"minutos_expira": 30}}, sellos_meta=1)
        with mock.patch.dict("os.environ", {"FX_TARDE_WOMPI_PUBLIC": "pub", "FX_TARDE_WOMPI_INTEGRITY": "integ",
                                            "FX_TARDE_WOMPI_EVENTS": "eventos"}):
            negocios.cargar()  # las llaves de Wompi se leen al cargar el negocio
        with db.db() as con:  # cada prueba empieza sin cupones, sellos ni pedidos de este negocio
            con.execute("DELETE FROM intentos_panel WHERE clave LIKE 'cupon:%'")
            for tabla in ("cupones", "cupones_usados", "sellos", "pedidos", "sesiones"):
                con.execute(f"DELETE FROM {tabla} WHERE negocio_id='fx-tarde'")

    def pagar(self, pedido, estado):
        from bot import pagos
        evento = pagos.armar_evento(pedido["referencia"], estado, pedido["total"] * 100, "eventos",
                                    f"tx-{estado}-{pedido['id']}", 1)
        return pagos.procesar_evento_pago("fx-tarde", evento)

    def pedido_con_link(self, telefono, codigo=None):
        cupon = [f"cupon {codigo}"] if codigo else []
        hablar("fx-tarde", telefono, ["hola", "1", "1", "0", "0", "Ana", "1", "Calle 10 #5-20", "1", *cupon, "si"])
        return pedido_de(telefono)

    def cancelar(self, pedido):
        dueno.manejar("fx-tarde", config.NEGOCIOS["fx-tarde"], f"cancelar {pedido['id']}")

    def test_cancelar_despues_no_devuelve_un_cupon_que_no_se_cobro(self):
        """La cadena completa: rechazo -> reusa el cupón en otro pedido -> paga tarde el primero -> se cancela.
        El primero nunca volvió a gastar el cupón, así que cancelarlo no puede devolverle un uso."""
        db.crear_cupon("fx-tarde", "TARDE3", "valor", 2000, 10, None)
        primero = self.pedido_con_link("ta-3", "TARDE3")
        self.pagar(primero, "DECLINED")
        self.pedido_con_link("ta-3", "TARDE3")  # segundo pedido con el mismo cupón
        self.pagar(primero, "APPROVED")
        self.cancelar(primero)
        self.assertEqual([c["usos"] for c in db.cupones("fx-tarde") if c["codigo"] == "TARDE3"], [1])
        self.assertIn("Ya usaste ese cupón", hablar("fx-tarde", "ta-3", ["hola", "1", "1", "0", "0", "Ana", "1",
                                                                          "Calle 10 #5-20", "1", "cupon TARDE3"]))

    def test_cancelar_despues_no_regala_sellos(self):
        """Lo mismo con los sellos: si al pagar tarde ya no tenía sellos, cancelar no se los devuelve."""
        with db.db() as con:
            db._sumar_sellos(con, "fx-tarde", db.cliente_huella("fx-tarde", "ta-4"), 1)
        primero = self.pedido_con_link("ta-4")
        self.assertEqual(primero["premio_sellos"], 1)  # domicilio gratis por su sello
        self.pagar(primero, "DECLINED")  # se le devuelve el sello
        segundo = self.pedido_con_link("ta-4")
        self.assertEqual(segundo["premio_sellos"], 1)  # y lo gasta en otro pedido
        with mock.patch("bot.notificaciones.descuento_repetido") as avisar:
            self.pagar(primero, "APPROVED")
        avisar.assert_called_once()
        self.cancelar(primero)
        self.assertEqual(db.sellos("fx-tarde", "ta-4"), 0)  # antes quedaba con 1 sello regalado

    def test_rechazo_y_reintento_aprobado_vuelve_a_gastar_el_cupon(self):
        db.crear_cupon("fx-tarde", "TARDE1", "valor", 2000, 10, None)
        pedido = self.pedido_con_link("ta-1", "TARDE1")
        self.assertEqual(pedido["cupon"], "TARDE1")
        self.pagar(pedido, "DECLINED")  # rechazado: el cupón se le devuelve
        self.assertEqual([c["usos"] for c in db.cupones("fx-tarde")], [0])
        _, resultado = self.pagar(pedido, "APPROVED")  # reintenta con el mismo link y pasa
        self.assertTrue(resultado["beneficio_ok"])
        self.assertEqual([c["usos"] for c in db.cupones("fx-tarde")], [1])  # quedó gastado otra vez
        self.assertIn("Ya usaste ese cupón", hablar("fx-tarde", "ta-1", ["hola", "1", "1", "0", "0", "Ana", "1",
                                                                          "Calle 10 #5-20", "1", "cupon TARDE1"]))

    def test_si_ya_lo_reuso_en_otro_pedido_avisa_al_dueno(self):
        db.crear_cupon("fx-tarde", "TARDE2", "valor", 2000, 10, None)
        primero = self.pedido_con_link("ta-2", "TARDE2")
        self.pagar(primero, "DECLINED")
        segundo = self.pedido_con_link("ta-2", "TARDE2")  # lo vuelve a usar mientras el primero está rechazado
        self.assertEqual(segundo["cupon"], "TARDE2")
        with mock.patch("bot.notificaciones.descuento_repetido") as avisar:
            _, resultado = self.pagar(primero, "APPROVED")  # y además paga el primero tarde
        self.assertFalse(resultado["beneficio_ok"])
        avisar.assert_called_once()


class TestProgramados(unittest.TestCase):
    def setUp(self):
        self.n = crear_negocio("fx-prog")  # abierto todos los días de 11:00 a 22:00

    def test_programar_una_hora_valida(self):
        r = hablar("fx-prog", "pr-1", PEDIDO + ["programar 9 pm"])
        self.assertIn("Pedido programado", r)
        self.assertIn("vie 9:00 p. m.", r)
        self.assertIn("listo para el *vie 9:00 p. m.*", hablar("fx-prog", "pr-1", ["si"]))
        self.assertEqual(pedido_de("pr-1")["para"], "2026-10-24T02:00:00+00:00")

    def test_horas_que_no_se_aceptan(self):
        hablar("fx-prog", "pr-2", PEDIDO)
        self.assertIn("al menos 30 minutos", hablar("fx-prog", "pr-2", ["programar 7:15 pm"]))
        self.assertIn("estamos cerrados", hablar("fx-prog", "pr-2", ["programar 23:30"]))
        self.assertIn("No entendí la hora", hablar("fx-prog", "pr-2", ["programar 15 pm"]))
        self.assertIn("No entendí la hora", hablar("fx-prog", "pr-2", ["programar 25:00"]))
        self.assertIsNone(db.cargar_sesion("fx-prog", "pr-2").get("para"))

    def test_con_el_negocio_cerrado_se_puede_programar(self):
        noche = datetime(2026, 10, 23, 23, 0, tzinfo=Z)
        self.assertIn("escribe *programar*", hablar("fx-prog", "pr-3", ["hola"], noche))
        r = hablar("fx-prog", "pr-3", ["programar"], noche)
        self.assertIn("estamos cerrados: elige tu pedido", r)
        r = hablar("fx-prog", "pr-3", PEDIDO[1:] + ["si"], noche)
        self.assertIn("escribe *programar* y la hora", r)  # no deja confirmar sin hora
        hablar("fx-prog", "pr-3", ["programar mañana 12:30 pm", "si"], noche)
        self.assertEqual(pedido_de("pr-3")["para"], "2026-10-24T17:30:00+00:00")

    def test_recordatorio_al_dueno_una_sola_vez(self):
        hablar("fx-prog", "pr-4", PEDIDO + ["programar 9 pm", "si"])
        with db.db() as con:  # que falten 20 minutos de verdad
            con.execute("UPDATE pedidos SET para=? WHERE telefono='pr-4'", (db.hace_utc(minutes=-20),))
        with mock.patch("bot.notificaciones.recordar_programado") as recordar:
            tareas.recordar_programados()
            tareas.recordar_programados()
        self.assertEqual([c.args[1]["telefono"] for c in recordar.call_args_list if c.args[1]["telefono"] == "pr-4"],
                         ["pr-4"])


class TestReporte(unittest.TestCase):
    def test_reporte_con_ventas_extra_y_calificacion(self):
        n = crear_negocio("fx-rep-sem", sugerencia=2, sellos_meta=5)
        hablar("fx-rep-sem", "rs-1", ["hola", "1", "1", "1", "0", "1", "Ana", "1", "Calle 10 #5-20", "1", "exacto", "si"])
        dueno.manejar("fx-rep-sem", n, f"entregado {pedido_de('rs-1')['id']}")
        hablar("fx-rep-sem", "rs-1", ["4"])
        r, _ = dueno.manejar("fx-rep-sem", n, "reporte")
        self.assertIn("Tu semana con el bot", r)
        self.assertIn("Vendido de más por adiciones y sugerencias: *$7.000*", r)  # tocineta 3.000 + gaseosa 4.000
        self.assertIn("Calificación promedio: 4.0", r)
        self.assertNotIn("rs-1", r)  # solo totales, nunca teléfonos

    def test_el_lunes_llega_solo_una_vez(self):
        n = crear_negocio("fx-lunes", dueno_telefono="573000000099")
        lunes = datetime(2026, 11, 16, 9, 0, tzinfo=Z)
        with mock.patch.dict(config.NEGOCIOS, {"fx-lunes": n}, clear=True), \
                mock.patch("bot.notificaciones.reporte_semanal") as enviar:
            tareas.reportes_semanales(lunes)
            tareas.reportes_semanales(lunes)
            tareas.reportes_semanales(datetime(2026, 11, 17, 9, 0, tzinfo=Z))  # martes: nada
        self.assertEqual(enviar.call_count, 1)


class TestPanelClientes(unittest.TestCase):
    def setUp(self):
        crear_negocio("fx-panel")
        crear_negocio("fx-panel-otro")
        db.guardar_clave_panel("fx-panel", generate_password_hash(CLAVE))
        with db.db() as con:
            con.execute("DELETE FROM intentos_panel")
        self.c = crear_app().test_client()
        self.c.get("/panel/entrar")
        with self.c.session_transaction() as s:
            csrf = s["csrf"]
        self.c.post("/panel/entrar", data={"negocio": "fx-panel", "clave": CLAVE, "csrf": csrf})
        with self.c.session_transaction() as s:
            self.csrf = s["csrf"]

    def test_adiciones_desde_el_panel(self):
        datos = {"csrf": self.csrf, "nombre_1": "Hamburguesa", "precio_1": "20000",
                 "adiciones_1": "Tocineta 3.000, Queso extra $2500, Sin cebolla", "nombre_2": "Gaseosa", "precio_2": "4000",
                 "sugerencia_1": "2", "sugerencia_2": "2", "sugerencia_3": "99"}  # repetida y una que no existe
        self.c.post("/panel/menu", data=datos)
        n = config.NEGOCIOS["fx-panel"]
        self.assertEqual(n["menu"][1]["adiciones"], [{"nombre": "Tocineta", "precio": 3000},
                                                     {"nombre": "Queso extra", "precio": 2500},
                                                     {"nombre": "Sin cebolla", "precio": 0}])
        self.assertEqual(n["sugerencias"], [2])
        r = self.c.post("/panel/menu", data={**datos, "adiciones_1": "Paga en nequi.com 1000"}, follow_redirects=True)
        self.assertIn("revisa el nombre", r.get_data(as_text=True))  # sin enlaces en lo que ve el cliente
        self.assertEqual(len(config.NEGOCIOS["fx-panel"]["menu"][1]["adiciones"]), 3)

    def test_crear_y_desactivar_cupon_solo_del_propio_negocio(self):
        r = self.c.post("/panel/clientes", data={"csrf": self.csrf, "accion": "crear_cupon", "codigo": "hola2026",
                                                 "tipo": "porcentaje", "valor": "15", "usos_max": "20", "dias": "7"},
                        follow_redirects=True)
        self.assertIn("HOLA2026 creado", r.get_data(as_text=True))
        r = self.c.post("/panel/clientes", data={"csrf": self.csrf, "accion": "crear_cupon", "codigo": "MUCHO",
                                                 "tipo": "porcentaje", "valor": "90", "usos_max": "5", "dias": "0"},
                        follow_redirects=True)
        self.assertIn("de 1 a 50 %", r.get_data(as_text=True))  # el panel no deja más del 50 %
        db.crear_cupon("fx-panel-otro", "AJENO1", "valor", 1000, 5, None)
        self.c.post("/panel/clientes", data={"csrf": self.csrf, "accion": "desactivar_cupon", "codigo": "AJENO1"})
        self.assertTrue(db.cupones("fx-panel-otro")[0]["activo"])  # no puede tocar el cupón de otro restaurante

    def test_sin_csrf_no_se_crea_nada(self):
        r = self.c.post("/panel/clientes", data={"accion": "crear_cupon", "codigo": "SINCSRF", "tipo": "valor",
                                                 "valor": "1000", "usos_max": "5", "dias": "0"})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(any(c["codigo"] == "SINCSRF" for c in db.cupones("fx-panel")))


if __name__ == "__main__":
    unittest.main()
