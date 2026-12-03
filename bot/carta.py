"""
CARTA WEB: una página con el menú completo para que el cliente arme todo su pedido de una vez (productos, cantidades,
adiciones, mitad y mitad, sabores) en vez de ir tocando listas en el chat.

Cómo funciona:
  1. Al saludar, el bot manda un botón "Ver la carta y pedir" con un link único: /carta/<token>.
     El token va FIRMADO (con PANEL_SECRET_KEY) y trae el negocio, el teléfono del cliente y el id de su conversación,
     así que nadie puede armar pedidos a nombre de otro número. Vale unas horas (VIGENCIA) y se usa una sola vez.
  2. La página pide el menú a /carta/<token>/datos (siempre el de HOY: agotados, precios, horario).
  3. "Enviar pedido" manda a /carta/<token>/enviar SOLO números: producto, cantidad, índices de adiciones, sabores y
     mitad. Nunca precios: el servidor calcula todo con el menú actual (calculos.py), igual que en el chat.
  4. El servidor revisa cada línea (validar_pedido), la guarda en la conversación del cliente y le escribe por WhatsApp
     lo que sigue (nombre, dirección, pago). Desde ahí es el mismo flujo de siempre.

Si falta URL_PUBLICA o PANEL_SECRET_KEY, o el negocio no la activó ("carta_web"), todo sigue por el chat como antes.
"""
import logging
import os

from flask import Blueprint, jsonify, render_template, request
from itsdangerous import BadData, URLSafeTimedSerializer

from . import cola, config, db, horario, ingredientes, negocios, whatsapp
from .calculos import opciones_mitad

log = logging.getLogger("domicilios")

SAL = "carta-web"
VIGENCIA = 2 * 3600       # segundos que dura el link
MAX_LINEAS = 60           # productos distintos en un pedido (el menú de Bambino's tiene 88)
MAX_POR_PRODUCTO = 20     # el mismo máximo del chat (flujo.MAX_POR_PRODUCTO)
BOTON = "Ver la carta y pedir"


# ---------------------------------------------------------------- el link
def _clave():
    clave = os.environ.get("PANEL_SECRET_KEY")
    return None if config.secreto_debil(clave) else clave


def url_base():
    """La dirección pública del bot (https://tu-dominio.com), o None si no se configuró URL_PUBLICA."""
    base = (os.environ.get("URL_PUBLICA") or "").strip().rstrip("/")
    return base if base.startswith(("https://", "http://")) and len(base) > 8 else None


def disponible(negocio):
    """¿Este negocio puede mandar la carta web? Si no, el cliente pide por el chat de siempre."""
    return bool(negocio.get("carta_web")) and _clave() is not None and url_base() is not None


def _serializador():
    return URLSafeTimedSerializer(_clave(), salt=SAL)


def crear_enlace(negocio_id, telefono, sesion):
    token = _serializador().dumps([negocio_id, telefono, sesion])
    return f"{url_base()}/carta/{token}"


def leer_token(token):
    """(negocio_id, telefono, sesion) si el link es auténtico y no venció; si no, None."""
    if _clave() is None:
        return None
    try:
        datos = _serializador().loads(token, max_age=VIGENCIA)
    except BadData:
        return None
    if (not isinstance(datos, list) or len(datos) != 3 or not all(isinstance(x, str) and x for x in datos)
            or datos[0] not in config.NEGOCIOS):
        return None
    return tuple(datos)


def mensaje_con_enlace(negocio_id, telefono, sesion, intro):
    """El mensaje con el botón de la carta. Si el botón no se puede mandar, el texto lleva el link."""
    enlace = crear_enlace(negocio_id, telefono, sesion)
    texto = (f"{intro}\n\n🛒 *Arma todo tu pedido en un solo lugar*: productos, adiciones y cantidades. "
             f"Toca el botón *{BOTON}* 👇\n{enlace}\n\n"
             "💬 ¿Prefieres pedir por aquí, en el chat? Escribe *chat*.")
    cuerpo = (f"{intro}\n\n🛒 Toca *{BOTON}* para armar todo tu pedido en un solo lugar.\n"
              "💬 ¿Prefieres pedir por aquí? Escribe *chat*.")
    return whatsapp.ConEnlace(texto, cuerpo, BOTON, enlace)


# ---------------------------------------------------------------- lo que ve la página
def _entero(x):
    return isinstance(x, int) and not isinstance(x, bool)


def datos_de_la_carta(negocio_id, negocio, ahora=None):
    """El menú de HOY listo para la página (JSON). Los números de producto y los índices de adiciones son los mismos
    que usa el chat, y es lo único que la página devuelve al enviar."""
    from . import textos  # aquí y no arriba: textos importa módulos que a su vez dependen de este
    ahora = ahora or horario.ahora_en(negocio)
    agotados = db.agotados(negocio_id)
    ing_agotados = db.ingredientes_agotados(negocio_id)
    productos = {}
    for num, item in negocio["menu"].items():
        p = {"num": num, "nombre": item["nombre"], "precio": item["precio"], "agotado": num in agotados}
        if item.get("descripcion"):
            p["descripcion"] = item["descripcion"]
        foto = item.get("foto")
        if isinstance(foto, str) and foto.startswith("https://"):
            p["foto"] = foto
        if item.get("adiciones"):
            p["adiciones"] = [{"nombre": a["nombre"], "precio": a["precio"]} for a in item["adiciones"]]
            if isinstance(item.get("incluidas"), int) and item["incluidas"] > 0:
                p["incluidas"] = item["incluidas"]
        if item.get("bolas") and item.get("sabores"):
            p["bolas"] = item["bolas"]
            p["sabores"] = list(item["sabores"])
        mitades = [n for n in opciones_mitad(negocio, num) if n not in agotados]
        if mitades:
            p["mitades"] = [{"num": n, "nombre": negocio["menu"][n]["nombre"]} for n in mitades]
        cambios = ingredientes.cambios_de(negocio, num, ing_agotados)
        if cambios:
            p["cambio"] = ingredientes.descripcion_del_cambio(cambios)
        productos[num] = p
    categorias = [{"nombre": nombre, "productos": [productos[n] for n in numeros]}
                  for nombre, numeros in textos.categorias(negocio).items()]
    abierto = horario.esta_abierto(negocio, ahora)
    recoger = negocio.get("recoger") or {}
    return {
        "nombre": negocio["nombre"], "emoji": negocio.get("emoji", "🍽️"),
        "categorias": categorias,
        "abierto": abierto,
        "mensaje_cerrado": None if abierto else horario.mensaje_cerrado(negocio),
        "puede_programar": bool(negocio.get("horario")),
        "pausado": db.esta_pausado(negocio_id),
        "recoger": ({"direccion": recoger.get("direccion") or ""} if recoger.get("activo") else None),
        "max_por_producto": MAX_POR_PRODUCTO,
    }


# ---------------------------------------------------------------- lo que manda la página
class PedidoInvalido(Exception):
    """El pedido que mandó la página no cuadra con el menú de hoy. El mensaje se le muestra al cliente."""


def validar_pedido(negocio_id, negocio, datos):
    """Revisa lo que mandó la página y devuelve (líneas, quitados, recoger).
    - líneas: [{"num", "cantidad", "extras": [índices], "sabores": [nombres], "mitad": num|None}] ya validadas.
    - quitados: nombres de productos que se agotaron mientras el cliente elegía (se sacan del pedido).
    Cualquier otra cosa rara (producto que no existe, adición inventada, cantidad absurda) lanza PedidoInvalido:
    nada se guarda a medias."""
    if not isinstance(datos, dict) or not isinstance(datos.get("items"), list):
        raise PedidoInvalido("No pudimos leer tu pedido. Recarga la página e inténtalo de nuevo.")
    if not 0 < len(datos["items"]) <= MAX_LINEAS:
        raise PedidoInvalido("Tu pedido está vacío. Elige al menos un producto.")
    agotados = db.agotados(negocio_id)
    ing_agotados = db.ingredientes_agotados(negocio_id)
    lineas, quitados, vistos = [], [], set()
    for it in datos["items"]:
        if not isinstance(it, dict):
            raise PedidoInvalido("Hay un producto que no se entiende. Recarga la página.")
        num, cantidad = it.get("num"), it.get("cantidad")
        if not _entero(num) or num not in negocio["menu"]:
            raise PedidoInvalido("Un producto ya no está en el menú. Recarga la página para ver la carta actualizada.")
        if num in vistos:
            raise PedidoInvalido("Hay un producto repetido en tu pedido. Recarga la página.")
        vistos.add(num)
        producto = negocio["menu"][num]
        if not _entero(cantidad) or not 1 <= cantidad <= MAX_POR_PRODUCTO:
            raise PedidoInvalido(f"La cantidad de {producto['nombre']} debe ser de 1 a {MAX_POR_PRODUCTO}.")
        if num in agotados:
            quitados.append(producto["nombre"])
            continue

        extras = it.get("extras") or []
        adiciones = producto.get("adiciones") or []
        if (not isinstance(extras, list) or len(set(map(str, extras))) != len(extras)
                or any(not _entero(i) or not 0 <= i < len(adiciones) for i in extras)):
            raise PedidoInvalido(f"Una adición de {producto['nombre']} ya no existe. Recarga la página.")

        sabores = it.get("sabores") or []
        pide = producto.get("bolas") and producto.get("sabores")
        if pide:
            if (not isinstance(sabores, list) or len(sabores) != producto["bolas"]
                    or any(not isinstance(x, str) or x not in producto["sabores"] for x in sabores)):
                raise PedidoInvalido(f"Elige los {producto['bolas']} sabores de {producto['nombre']}.")
        elif sabores:
            raise PedidoInvalido(f"{producto['nombre']} no lleva sabores. Recarga la página.")

        mitad = it.get("mitad")
        if mitad is not None:
            if not _entero(mitad) or mitad not in opciones_mitad(negocio, num):
                raise PedidoInvalido(f"La otra mitad de {producto['nombre']} no es válida. Recarga la página.")
            if mitad in agotados:
                raise PedidoInvalido(f"{negocio['menu'][mitad]['nombre']} se agotó. Elige otro sabor para la otra mitad.")
        lineas.append({"num": num, "cantidad": cantidad, "extras": sorted(extras),
                       "sabores": list(sabores) if pide else [], "mitad": mitad,
                       "cambios": ingredientes.cambios_de(negocio, num, ing_agotados)})
    if not lineas:
        raise PedidoInvalido("Lo que elegiste se agotó 😔 Recarga la página para ver lo que hay.")
    recoger = datos.get("recoger")
    if recoger is not None and not isinstance(recoger, bool):
        raise PedidoInvalido("No se entendió si es domicilio o recoger. Recarga la página.")
    return lineas, quitados, bool(recoger)


# ---------------------------------------------------------------- las rutas
def registrar(app):
    bp = Blueprint("carta", __name__, template_folder="plantillas", static_folder="estaticos",
                   static_url_path="/carta-archivos")  # uno nuevo por app (las pruebas crean varias)

    @bp.after_request
    def cabeceras(respuesta):
        respuesta.headers["X-Frame-Options"] = "DENY"
        respuesta.headers["X-Content-Type-Options"] = "nosniff"
        respuesta.headers["Referrer-Policy"] = "no-referrer"  # el link trae el token: no se comparte con nadie
        respuesta.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' https: data:; "
            "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        if request.endpoint != "carta.static":
            respuesta.headers["Cache-Control"] = "no-store"  # cada link es de un solo cliente
        return respuesta

    def _autenticar(token):
        datos = leer_token(token)
        if datos is None:
            return None
        negocios.refrescar()
        return datos if datos[0] in config.NEGOCIOS else None

    @bp.get("/carta/<token>")
    def pagina(token):
        if _autenticar(token) is None:
            return render_template("carta/vencido.html"), 410
        return render_template("carta/carta.html", token=token)

    @bp.get("/carta/<token>/datos")
    def datos(token):
        auth = _autenticar(token)
        if auth is None:
            return jsonify(estado="vencido"), 410
        negocio_id, telefono, sesion = auth
        negocio = config.NEGOCIOS[negocio_id]
        s = db.cargar_sesion(negocio_id, telefono)
        if s is None or s.get("sesion") != sesion:
            return jsonify(estado="vencido"), 410
        if not s.get("carta_web"):
            return jsonify(estado="ya"), 200
        return jsonify(estado="ok", **datos_de_la_carta(negocio_id, negocio))

    @bp.post("/carta/<token>/enviar")
    def enviar(token):
        from . import flujo  # aquí y no arriba: flujo también usa este módulo
        auth = _autenticar(token)
        if auth is None:
            return jsonify(estado="vencido"), 410
        negocio_id, telefono, sesion = auth
        negocio = config.NEGOCIOS[negocio_id]
        try:
            lineas, quitados, recoger = validar_pedido(negocio_id, negocio, request.get_json(silent=True))
        except PedidoInvalido as e:
            return jsonify(estado="error", mensaje=str(e)), 400
        # Todo lo de este cliente pasa por su fila de la cola, igual que sus mensajes de WhatsApp: no se pisan
        resultado = cola.ejecutar_y_esperar(telefono, flujo.recibir_pedido_web, negocio_id, telefono, sesion,
                                            lineas, quitados, recoger)
        if resultado["estado"] == "ok":
            cola.encolar(telefono, whatsapp.enviar, negocio["phone_id"], telefono, resultado["respuesta"])
            return jsonify(estado="ok", quitados=quitados)
        codigo = {"vencido": 410, "ya": 200}.get(resultado["estado"], 409)
        return jsonify(estado=resultado["estado"], mensaje=resultado.get("mensaje", "")), codigo

    app.register_blueprint(bp)
