"""
DEMO: SOLO UN SIMULADOR para mostrarles el bot a los restaurantes. No es el bot en funcionamiento:
no envía WhatsApp reales, no se conecta a Meta ni a Wompi y no cobra dinero.
Existe para poder enseñar y vender el bot mientras se tramitan las cuentas de Meta y Wompi.
  python demo.py        abre http://127.0.0.1:5000/demo

Usa el MISMO bot de verdad (conversación, pagos con firma, panel del dueño, avisos), con estas diferencias:
- Los mensajes de WhatsApp no salen a internet: se guardan en un "buzón" en memoria y la página los muestra
  en dos celulares (el del cliente y el del dueño).
- Wompi es una página de pago de mentira que manda un aviso FIRMADO igual que el real, así que el pago pasa
  por las mismas verificaciones del bot.

Seguridad: solo existe si DEMO=1 (lo pone demo.py). Solo actúa sobre el negocio "demo" (nunca toca otros
restaurantes) y solo responde a visitas desde este mismo computador, salvo que se ponga DEMO_PUBLICA=1.
"""
import itertools
import os
import re
import threading
from datetime import datetime
from urllib.parse import parse_qs, urlparse

from flask import Blueprint, abort, jsonify, redirect, render_template, request, session, url_for

from . import antispam, config, db, dueno, flujo, fudo, negocios, pagos, textos, whatsapp
from .calculos import plata

NEGOCIO = "demo"
TEL_CLIENTE = "573001112233"
TEL_DUENO = "573009998877"
UBICACION = (4.6533, -74.0836)  # un punto en Bogotá, para el botón "enviar ubicación"
MAX_MENSAJES = 400              # el buzón guarda los últimos; una demo nunca necesita más

bp = Blueprint("demo", __name__, url_prefix="/demo", template_folder="plantillas")
_buzon = []                     # [{id, chat: "cliente"|"dueno", de: "yo"|"bot", texto, hora}]
_ids = itertools.count(1)
_candado = threading.Lock()
_originales = {}


ADICIONES_HAMBURGUESA = [{"nombre": "Tocineta", "precio": 3000}, {"nombre": "Queso extra", "precio": 2500}, {"nombre": "Sin cebolla", "precio": 0}]
ADICIONES_PIZZA = [{"nombre": "Borde de queso", "precio": 4000}, {"nombre": "Doble pepperoni", "precio": 3500}]
# Cada tipo de producto ofrece lo que le va: a las papas queso o tocineta, a la bebida hielo, al postre helado
ADICIONES_PAPAS = [{"nombre": "Queso cheddar", "precio": 3000}, {"nombre": "Tocineta", "precio": 3000},
                   {"nombre": "Salsa de la casa", "precio": 0}, {"nombre": "Sin sal", "precio": 0}]
ADICIONES_AROS = [{"nombre": "Salsa BBQ", "precio": 0}, {"nombre": "Salsa ranch", "precio": 1500}]
ADICIONES_ALITAS = [{"nombre": "Salsa extra", "precio": 2000}, {"nombre": "Bien picantes", "precio": 0},
                    {"nombre": "Con papas", "precio": 5000}]
ADICIONES_PALITOS = [{"nombre": "Salsa marinara", "precio": 2000}, {"nombre": "Salsa de ajo", "precio": 2000}]
ADICIONES_GASEOSA = [{"nombre": "Con hielo", "precio": 0}, {"nombre": "Con limón", "precio": 0}]
ADICIONES_JUGO = [{"nombre": "Sin azúcar", "precio": 0}, {"nombre": "En leche", "precio": 1500},
                  {"nombre": "Tamaño grande", "precio": 3000}]
ADICIONES_AGUA = [{"nombre": "Con hielo", "precio": 0}, {"nombre": "Con limón", "precio": 0}]
ADICIONES_POSTRE = [{"nombre": "Bola de helado extra", "precio": 3000}, {"nombre": "Salsa de chocolate", "precio": 1500},
                    {"nombre": "Salsa de arequipe", "precio": 1500}]
# Heladería: el helado viene con 1 topping (los demás a $500) y las fresas con crema con 3 (más su salsa)
TOPPINGS_HELADO = [{"nombre": n, "precio": 500} for n in (
    "Maní", "Chicles", "Pepitas de colores", "Chips de colores", "Mini Oreo", "Chips de chocolate", "Coco rallado")]
TOPPINGS_FRESAS = [{"nombre": n, "precio": 500} for n in (
    "Maní", "Mini Oreo", "Leche Klim", "M&M's", "Chicles", "Coco rallado", "Chips de chocolate",
    "Pepitas de colores", "Chips de colores")]
SABORES_HELADO = ("Mandarina 🍊", "Chocolate 🤎", "Brownie 🥧", "Macadamia", "Vainilla 🤍", "Ron pasas",
                  "Maracululo 🍋", "3 leches 🥛", "Frutos rojos ❤️", "Capuchino")
SABORES_PAVE = ("Leche Klim", "Milo", "Maracuyá", "Frutos rojos", "Flips", "Chococrispi", "Lulo")
SALSAS_FRESAS = ("Arequipe", "Lechera", "Chocolate Hershey's")
CUPON_DEMO = "BIENVENIDA"      # 10 % de descuento, para mostrar los cupones en la demo


def _heladeria(desde):
    """Helados (10 sabores), pavés (7) y fresas con crema (una por salsa), numerados desde "desde"."""
    productos = [{"nombre": f"Helado de {sabor.lower()}", "precio": 6000, "categoria": "Helados",
                  "adiciones": TOPPINGS_HELADO, "incluidas": 1, "ingredientes": [sabor.split(" ")[0].lower()]}
                 for sabor in SABORES_HELADO]
    productos += [{"nombre": f"Pavé de {sabor.lower()}", "precio": 10000, "categoria": "Pavés"}
                  for sabor in SABORES_PAVE]
    productos += [{"nombre": f"Fresas con crema y {salsa.lower()}", "precio": 15000, "categoria": "Fresas con crema",
                   "adiciones": TOPPINGS_FRESAS, "incluidas": 3, "ingredientes": ["fresas", "crema", salsa.lower()]}
                  for salsa in SALSAS_FRESAS]
    return {desde + i: {"fudo_id": str(1000 + desde + i), **p} for i, p in enumerate(productos)}


def negocio_demo():
    """El restaurante de la demostración: abierto 24 horas, todos los días, para que nunca salga "cerrado"."""
    return {
        "nombre": "Burger & Pizza La Esquina",
        "emoji": "🍔",
        "phone_id": "DEMO",
        "dueno_telefono": TEL_DUENO,
        "telefono_local": "3000000000",
        "plantilla_aviso": None,
        "plantilla_idioma": "es",
        "sticker": "https://ejemplo.com/sticker-de-bienvenida.webp",  # de ejemplo: la demo no lo descarga
        "zona_horaria": "America/Bogota",
        "politica_datos": None,
        "prefijo_env": "DEMO",
        "menu": {
            1: {"fudo_id": "1001", "nombre": "Hamburguesa clásica", "precio": 22000, "categoria": "Hamburguesas",
                "adiciones": ADICIONES_HAMBURGUESA},
            2: {"fudo_id": "1002", "nombre": "Hamburguesa doble queso", "precio": 28000, "categoria": "Hamburguesas",
                "adiciones": ADICIONES_HAMBURGUESA},
            3: {"fudo_id": "1003", "nombre": "Hamburguesa con tocineta", "precio": 27000, "categoria": "Hamburguesas",
                "adiciones": ADICIONES_HAMBURGUESA},
            4: {"fudo_id": "1004", "nombre": "Hamburguesa de pollo", "precio": 24000, "categoria": "Hamburguesas",
                "adiciones": ADICIONES_HAMBURGUESA},
            5: {"fudo_id": "1005", "nombre": "Hamburguesa vegetariana", "precio": 23000, "categoria": "Hamburguesas",
                "adiciones": ADICIONES_HAMBURGUESA},
            6: {"fudo_id": "1006", "nombre": "Pizza hawaiana personal", "precio": 24000, "categoria": "Pizzas", "adiciones": ADICIONES_PIZZA},
            7: {"fudo_id": "1007", "nombre": "Pizza pepperoni personal", "precio": 26000, "categoria": "Pizzas", "adiciones": ADICIONES_PIZZA},
            8: {"fudo_id": "1008", "nombre": "Pizza mexicana personal", "precio": 27000, "categoria": "Pizzas", "adiciones": ADICIONES_PIZZA},
            9: {"fudo_id": "1009", "nombre": "Pizza vegetariana personal", "precio": 25000, "categoria": "Pizzas", "adiciones": ADICIONES_PIZZA},
            10: {"fudo_id": "1010", "nombre": "Pizza familiar de la casa", "precio": 52000, "categoria": "Pizzas", "adiciones": ADICIONES_PIZZA},
            11: {"fudo_id": "1011", "nombre": "Papas a la francesa", "precio": 8000, "categoria": "Acompañamientos",
                 "adiciones": ADICIONES_PAPAS},
            12: {"fudo_id": "1012", "nombre": "Aros de cebolla", "precio": 9000, "categoria": "Acompañamientos", "adiciones": ADICIONES_AROS},
            13: {"fudo_id": "1013", "nombre": "Alitas BBQ x 6", "precio": 18000, "categoria": "Acompañamientos",
                 "adiciones": ADICIONES_ALITAS},
            14: {"fudo_id": "1014", "nombre": "Palitos de queso x 5", "precio": 12000, "categoria": "Acompañamientos",
                 "adiciones": ADICIONES_PALITOS},
            15: {"fudo_id": "1015", "nombre": "Gaseosa 400 ml", "precio": 4500, "categoria": "Bebidas", "adiciones": ADICIONES_GASEOSA},
            16: {"fudo_id": "1016", "nombre": "Limonada de coco", "precio": 9000, "categoria": "Bebidas", "adiciones": ADICIONES_JUGO},
            17: {"fudo_id": "1017", "nombre": "Jugo natural en agua", "precio": 7000, "categoria": "Bebidas", "adiciones": ADICIONES_JUGO},
            18: {"fudo_id": "1018", "nombre": "Agua sin gas", "precio": 3500, "categoria": "Bebidas", "adiciones": ADICIONES_AGUA},
            19: {"fudo_id": "1019", "nombre": "Brownie con helado", "precio": 12000, "categoria": "Postres", "adiciones": ADICIONES_POSTRE},
            20: {"fudo_id": "1020", "nombre": "Copa de helado", "precio": 9000, "categoria": "Postres", "adiciones": ADICIONES_POSTRE},
            # Para mostrar "agotado carne desmechada por pollo desmechado" (ver bot/ingredientes.py)
            21: {"fudo_id": "1021", "nombre": "Salchipapa ranchera", "precio": 22000, "categoria": "Salchipapas",
                 "adiciones": ADICIONES_PAPAS,
                 "ingredientes": ["papa", "salchicha ranchera", "carne desmechada", "queso", "salsa de la casa"]},
            **_heladeria(22),
        },
        "horario": {d: ("00:00", "00:00") for d in range(7)},  # cierre <= apertura = abierto todo el día
        "zonas": {
            1: {"nombre": "Chapinero", "costo": 4000, "minimo": 15000},
            2: {"nombre": "Teusaquillo", "costo": 5000, "minimo": 20000},
            # Con horario de entrega: muestra cómo una zona se "cierra sola" a cierta hora
            3: {"nombre": "Usaquén", "costo": 7000, "minimo": 30000, "horario": ("10:00", "22:00")},
        },
        # Domicilio por distancia: el botón 📍 de la demo manda un punto a unos 2,9 km de este local
        "ubicacion_local": "4.668000,-74.070000",
        "tarifas_km": [{"hasta": 2.0, "costo": 3000, "minimo": 15000},
                       {"hasta": 4.0, "costo": 5000, "minimo": 20000},
                       {"hasta": 6.0, "costo": 7000, "minimo": 30000, "horario": ("10:00", "22:00")}],
        # Antes de cerrar ofrece lo que falte, en este orden: bebida, postre, acompañamiento
        "sugerencias": [15, 19, 11],
        "sellos_meta": 3,          # en la demo bastan 3 pedidos entregados para el domicilio gratis
        "enlace_resenas": "https://g.page/r/ejemplo-de-tu-restaurante/review",
        "reporte_semanal": True,
        # Recoger en el local: al saludar, el bot pregunta "¿domicilio o recoger?"
        "recoger": {"activo": True, "direccion": "Calle 85 #12-34, Chapinero (dirección de ejemplo)",
                    "tiempo": "20 minutos"},
        # Carta virtual: después de "domicilio o recoger" el bot manda el link para elegir todo en una página
        "carta": {"activo": True, "numero": None},
        # Fudo SIMULADO: los pedidos pagados "llegan a Fudo" y se ve en el celular del dueño (ver _venta_fudo_demo)
        "fudo": {"activo": True, "enviar_efectivo": False, "producto_domicilio": "9999"},
        "pagos": {
            "efectivo": True,
            "transferencia": "Nequi 300 000 0000 a nombre de La Esquina (cuenta de ejemplo)",
            "link": {"minutos_expira": 30},
        },
    }


# ---------------------------------------------------------------- buzón (reemplaza a WhatsApp)
def _guardar(chat, de, texto):
    # El sticker de bienvenida: en WhatsApp sale como imagen antes del saludo; aquí, como una burbuja que lo indica
    if isinstance(texto, whatsapp.ConSticker):
        _guardar(chat, de, "🧸 [Aquí llega el sticker de bienvenida del restaurante]")
        with _candado:
            _buzon[-1]["sticker"] = True
        texto = texto.base
    # Igual que en WhatsApp real: si trae lista para tocar se ve el cuerpo con su botón; si no, el texto numerado
    filas = texto.filas if isinstance(texto, whatsapp.ConLista) else None
    boton = texto.boton if filas else None
    # El link a la carta virtual: en WhatsApp es un botón "Ver la carta" debajo del mensaje
    enlace = {"texto": texto.boton, "url": texto.url} if isinstance(texto, whatsapp.ConBoton) else None
    # Los botones del saludo (Domicilio / Recoger / Hablar con alguien): se ven debajo y se pueden tocar
    botones = ([{"id": i, "title": titulo} for i, titulo in texto.botones]
               if isinstance(texto, whatsapp.ConBotones) else None)
    texto = (texto.cuerpo if filas or botones else (texto.previo + texto.cuerpo) if enlace else str(texto))
    with _candado:
        _buzon.append({"id": next(_ids), "chat": chat, "de": de, "texto": _links_de_pago(texto), "filas": filas,
                       "boton": boton, "enlace": enlace, "botones": botones, "hora": datetime.now().strftime("%H:%M")})
        del _buzon[:-MAX_MENSAJES]


def _chat_de(telefono):
    return {TEL_CLIENTE: "cliente", TEL_DUENO: "dueno"}.get(telefono)


def _enviar(phone_id, to, texto):
    if _chat_de(to):
        _guardar(_chat_de(to), "bot", texto)
    return True


def _reenviar_imagen(phone_id, to, media_id, texto):
    if _chat_de(to):
        _guardar(_chat_de(to), "bot", "🖼️ [Foto del comprobante que mandó el cliente]\n\n" + texto)
    return True


def _plantilla(phone_id, to, nombre, idioma, parametros):
    return _enviar(phone_id, to, " · ".join(parametros))


def _links_de_pago(texto):
    """El link de Wompi de la demo no abriría un pago real: se cambia por la página de pago de demostración.
    Se busca con una expresión regular porque el link puede venir en cualquier parte (p. ej. después de un salto de línea)."""
    def a_demo(encontrado):
        referencia = parse_qs(urlparse(encontrado.group()).query).get("reference", [""])[0]
        return f"/demo/pagar/{referencia}"
    return re.sub(re.escape(config.CHECKOUT_WOMPI) + r"\S*", a_demo, texto)


_ventas_fudo = itertools.count(48201)


def _venta_fudo_demo(negocio_id, negocio, pedido):
    """En vez de llamar a Fudo de verdad, arma la misma venta (así se revisa que todo esté bien) y le muestra al
    dueño lo que vería en su caja. Para cualquier negocio que no sea el de la demo, usa el Fudo real."""
    if negocio_id != NEGOCIO:
        return _originales["crear_venta"](negocio_id, negocio, pedido)
    operaciones = fudo.armar_venta(negocio, pedido)["atomic:operations"]
    venta = str(next(_ventas_fudo))
    productos = [o["data"] for o in operaciones[1:]]
    lineas = [f"🧾 [FUDO · simulado] Pedido #{pedido['id']} creado en Fudo como venta #{venta}"]
    lineas += [f"  {d['attributes']['quantity']} x producto {d['relationships']['product']['data']['id']} "
               f"{plata(d['attributes']['price'])}" + (f"  ({d['attributes']['comment']})" if d['attributes'].get('comment') else "")
               for d in productos]
    lineas.append(f"  {operaciones[0]['data']['attributes']['comment']}")
    _guardar("dueno", "bot", "\n".join(lineas))
    return venta


def _llaves_fudo_demo(negocio):
    return negocio.get("prefijo_env") == "DEMO" or _originales["llaves_puestas"](negocio)


def conectar_buzon():
    """Hace que todo lo que el bot "manda por WhatsApp" quede en el buzón de la demo, y que Fudo sea simulado."""
    if not _originales:
        _originales.update(enviar=whatsapp.enviar, reenviar_imagen=whatsapp.reenviar_imagen,
                           enviar_plantilla=whatsapp.enviar_plantilla, crear_venta=fudo.crear_venta,
                           llaves_puestas=fudo.llaves_puestas)
    whatsapp.enviar, whatsapp.reenviar_imagen, whatsapp.enviar_plantilla = _enviar, _reenviar_imagen, _plantilla
    fudo.crear_venta, fudo.llaves_puestas = _venta_fudo_demo, _llaves_fudo_demo


def desconectar_buzon():
    """Deja WhatsApp y Fudo como estaban (lo usan las pruebas)."""
    for nombre in ("enviar", "reenviar_imagen", "enviar_plantilla"):
        setattr(whatsapp, nombre, _originales[nombre])
    fudo.crear_venta, fudo.llaves_puestas = _originales["crear_venta"], _originales["llaves_puestas"]


def negocio_de_la_demo():
    """El negocio de ejemplo, o con la carta de un restaurante de verdad (python demo.py --bambinos).
    Del restaurante se toman solo el nombre, el menú, los barrios y las sugerencias: lo demás sigue siendo de
    demostración (abierto 24 horas, pagos de mentira, sin Fudo y sin enviar nada a nadie)."""
    base = negocio_demo()
    archivo = os.environ.get("DEMO_RESTAURANTE")
    if not archivo:
        return base
    with open(archivo, encoding="utf-8") as f:
        real = negocios.desde_json(f.read())
    base.update(nombre=real["nombre"], emoji=real.get("emoji") or base["emoji"], menu=real["menu"],
                zonas=real["zonas"], sugerencias=real.get("sugerencias") or [], sticker=None)
    base["recoger"] = {"activo": True, "direccion": os.environ.get("DEMO_DIRECCION_LOCAL") or "Dirección del local",
                       "tiempo": "20 minutos"}
    base["fudo"] = {"activo": False, "enviar_efectivo": False, "producto_domicilio": None}
    base.pop("ubicacion_local", None)
    base.pop("tarifas_km", None)
    return base


def reiniciar():
    """Deja la demo como nueva: sin pedidos, sin conversaciones y con el menú original."""
    db.reiniciar_negocio(NEGOCIO, (TEL_CLIENTE, TEL_DUENO))
    negocios.guardar(NEGOCIO, negocio_de_la_demo())
    _crear_cupon_demo()
    with _candado:
        _buzon.clear()


def _crear_cupon_demo():
    db.crear_cupon(NEGOCIO, CUPON_DEMO, "porcentaje", 10, 100, None)  # si ya existe, no hace nada


def registrar(app):
    conectar_buzon()
    if NEGOCIO not in config.NEGOCIOS:
        negocios.guardar(NEGOCIO, negocio_de_la_demo())
    _crear_cupon_demo()
    app.register_blueprint(bp)


@bp.before_request
def solo_este_computador():
    if os.environ.get("DEMO_PUBLICA") != "1" and request.remote_addr not in ("127.0.0.1", "::1"):
        abort(404)
    negocios.refrescar()


# ---------------------------------------------------------------- páginas
@bp.get("/")
def inicio():
    return render_template("demo/demo.html", negocio=config.NEGOCIOS[NEGOCIO])


@bp.get("/mensajes")
def mensajes():
    desde = request.args.get("desde", 0, type=int)
    with _candado:
        nuevos = [m for m in _buzon if m["id"] > desde]
    return jsonify(nuevos)


AVISO_SPAM = ("🚫 El bot ignoró este mensaje: llegaron demasiados seguidos (protección anti-spam). "
              "En WhatsApp real no responde nada; espera unos segundos y vuelve a escribir.")


def _cliente_escribe(texto):
    """Muestra el mensaje del cliente y le aplica la MISMA regla anti-spam que WhatsApp (bot/antispam.py).
    Devuelve False si hay que ignorarlo. En la demo se muestra un aviso (una vez por ráfaga) para que se vea
    por qué el bot no contestó."""
    _guardar("cliente", "yo", texto)
    db.mensaje_nuevo(f"demo-{next(_ids)}-{datetime.now().timestamp()}", TEL_CLIENTE)
    if not antispam.es_spam(TEL_CLIENTE):
        return True
    with _candado:
        ultimo_bot = next((m for m in reversed(_buzon) if m["chat"] == "cliente" and m["de"] != "yo"), None)
    if not ultimo_bot or ultimo_bot["texto"] != AVISO_SPAM:
        _guardar("cliente", "sistema", AVISO_SPAM)
    return False


def _texto_recibido(llave):
    """Un texto que mandó la página de la demo, sin espacios a los lados y recortado al máximo del bot.
    Si llega otra cosa (un número, una lista, nada de JSON...) responde 400: la culpa es de quien lo mandó.
    Antes un número aquí rompía el servidor (500), porque .strip() solo existe para textos. Lo encontró Geronimo
    mandándole datos raros a la demo (pruebas_de_ataque/datos_raros.py)."""
    datos = request.get_json(silent=True)
    if not isinstance(datos, dict):
        abort(400, "Se esperaba un JSON como {\"texto\": \"hola\"}.")
    valor = datos.get(llave, "")
    if not isinstance(valor, str):
        abort(400, f"\"{llave}\" debe ser un texto.")
    return valor.strip()[:flujo.MAX_TEXTO]


@bp.post("/cliente")
def cliente():
    texto = _texto_recibido("texto")
    # Al tocar una opción de una lista, en el chat se ve su título y al bot le llega su id, como en WhatsApp
    visible = _texto_recibido("visible") or texto
    if texto and _cliente_escribe(visible):
        respuesta = flujo.handle_message(NEGOCIO, TEL_CLIENTE, texto)
        if respuesta is None:  # pidió hablar con alguien: en WhatsApp el bot no contesta mientras tanto
            _guardar("cliente", "sistema", "🤖 El bot no responde: este cliente está esperando a alguien del local.")
        else:
            _guardar("cliente", "bot", respuesta)
    return jsonify(ok=True)


@bp.post("/ubicacion")
def ubicacion():
    if _cliente_escribe("📍 Ubicación enviada"):
        _guardar("cliente", "bot", flujo.recibir_ubicacion(NEGOCIO, TEL_CLIENTE, *UBICACION))
    return jsonify(ok=True)


@bp.post("/comprobante")
def comprobante():
    if _cliente_escribe("🖼️ Foto del comprobante de pago"):
        _guardar("cliente", "bot", flujo.recibir_comprobante(NEGOCIO, TEL_CLIENTE, "demo-foto"))
    return jsonify(ok=True)


@bp.post("/dueno")
def dueno_escribe():
    texto = _texto_recibido("texto")
    if not texto:
        return jsonify(ok=True)
    _guardar("dueno", "yo", texto)
    resultado = dueno.manejar(NEGOCIO, config.NEGOCIOS[NEGOCIO], texto)
    if resultado is None:
        _guardar("dueno", "bot", "Ese no es un comando del dueño. Escribe *ayuda* para ver la lista.")
    else:
        respuesta, avisos = resultado
        dueno.enviar_avisos(config.NEGOCIOS[NEGOCIO], avisos)
        _guardar("dueno", "bot", respuesta)
    return jsonify(ok=True)


@bp.post("/reiniciar")
def reiniciar_demo():
    reiniciar()
    return jsonify(ok=True)


@bp.get("/panel")
def entrar_al_panel():
    """Entra al panel web del restaurante de demostración sin clave (solo existe en modo demo)."""
    session.clear()
    session.permanent = True
    session["negocio_id"] = NEGOCIO
    session["demo"] = True  # panel.requiere_entrar solo acepta esto para el negocio "demo" y con DEMO=1
    return redirect(url_for("panel.inicio"))


# ---------------------------------------------------------------- Wompi de demostración
@bp.route("/pagar/<referencia>", methods=["GET", "POST"])
def pagar(referencia):
    pagos.expirar_pedidos_vencidos()
    pedido = db.pedido_por_referencia(NEGOCIO, referencia)
    if pedido is None:
        abort(404)
    if request.method == "POST":
        if pedido["estado_pago"] == "PENDIENTE":
            aprobado = request.form.get("resultado") == "aprobar"
            link = config.NEGOCIOS[NEGOCIO]["pagos"]["link"]
            # El mismo aviso FIRMADO que mandaría Wompi: pasa por la verificación de firma y de monto del bot
            evento = pagos.armar_evento(referencia, "APPROVED" if aprobado else "DECLINED", pedido["total"] * 100,
                                        link["events_secret"], f"demo-{pedido['id']}-{datetime.now():%H%M%S%f}",
                                        int(datetime.now().timestamp()))
            _, cambio = pagos.procesar_evento_pago(NEGOCIO, evento)
            if cambio:
                _guardar("cliente", "bot", textos.texto_resultado_pago(config.NEGOCIOS[NEGOCIO], cambio))
        # Después de pagar se vuelve a la página con GET: recargarla no muestra "¿reenviar formulario?"
        return redirect(url_for("demo.pagar", referencia=referencia))
    negocio = config.NEGOCIOS[NEGOCIO]
    domicilio = next((z["costo"] for z in negocio["zonas"].values() if z["nombre"] == pedido["zona"]), None)
    return render_template("demo/pagar.html", pedido=pedido, negocio=negocio, valor=plata(pedido["total"]),
                           domicilio=plata(domicilio) if domicilio is not None else None)
