"""
CARTA VIRTUAL: una página con el menú donde el cliente arma todo su pedido de una vez (botones + y −, adiciones)
y le da "Enviar pedido". El pedido vuelve a la conversación de WhatsApp, que sigue como siempre: nombre, barrio,
dirección, pago y confirmación. Así el cliente no tiene que tocar producto por producto en el chat.

Cómo funciona:
1. Al elegir domicilio o recoger, el bot manda un botón "Ver la carta" con un link que es solo de ese cliente
   (/carta/<token>). En la base se guarda el sha256 del token, nunca el link: quien lea la base no puede abrirlo.
2. La página muestra el menú de HOY (precios, agotados, adiciones) y lo que el cliente ya llevaba.
3. Al enviar, el servidor revisa TODO otra vez (productos, cantidades, adiciones) y calcula los precios con el menú:
   la página solo manda números de producto, cantidades e índices de adiciones, nunca precios.
4. El pedido entra a la conversación en la misma fila de la cola que los mensajes del cliente (en orden) y el bot
   le escribe por WhatsApp: "Recibí tu pedido... ¿a nombre de quién?".

Se activa por restaurante en el panel ("Carta virtual") y necesita URL_PUBLICA en el servidor
(ej: https://bot-domicilios-whatsapp.onrender.com), porque el link lo arma el bot fuera de una visita web.
Si falta cualquiera de los dos, el bot pide por el chat como siempre.
"""
import hashlib
import os
import re
import secrets

from flask import Blueprint, g, jsonify, render_template, request

from . import cola, config, db, ingredientes, negocios, pagos, textos, whatsapp  # noqa: F401 (pagos antes que textos: se importan entre sí)
from .calculos import extras_elegidos, plata, precio_unidad, subtotal, zona_de

MINUTOS = 60  # el link vence en 1 hora (el mensaje que lo trae lo avisa)
MAX_LINEAS = 60             # productos distintos en un pedido: nadie necesita más
TOKEN = re.compile(r"[A-Za-z0-9_-]{20,64}")
URL_VALIDA = re.compile(r"https://[a-z0-9.-]+(?::[0-9]{1,5})?|http://(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?")
BOTON = "Ver la carta"

# Los pasos de la conversación en que el cliente todavía está eligiendo productos: ahí la carta llena el carrito
ELIGIENDO = ("CARTA", "MENU", "REEMPLAZO", "CANTIDAD", "ADICIONES")
# Los pasos después de elegir y antes de confirmar: escribiendo "carta" puede volver a cambiar su pedido
EDITABLES = ("SUGERENCIA", "NOMBRE", "ZONA", "DIRECCION", "MISMA_DIRECCION", "PAGO", "EFECTIVO", "CONFIRMAR")


def url_publica():
    """La dirección pública del bot, sin "/" al final, o "" si no está (o no es válida)."""
    url = os.environ.get("URL_PUBLICA", "").strip().rstrip("/").lower()
    return url if URL_VALIDA.fullmatch(url) else ""


def activa(negocio):
    """¿Este restaurante usa la carta virtual? (prendida en el panel y con URL_PUBLICA en el servidor)"""
    return bool((negocio.get("carta") or {}).get("activo")) and bool(url_publica())


def huella(token):
    return hashlib.sha256(token.encode()).hexdigest()


def nuevo_link(negocio_id, telefono, s):
    """Crea un link nuevo para este cliente (el anterior deja de servir) y lo anota en su conversación."""
    token = secrets.token_urlsafe(24)
    db.crear_carta(huella(token), negocio_id, telefono)
    s["carta"] = huella(token)
    return f"{url_publica()}/carta/{token}"


def mensaje(texto, url):
    """El mensaje con el botón "Ver la carta". Si el botón no llega, el link va escrito en el texto."""
    texto = f"{texto}\n\n⏳ El link vence en {_duracion()}."
    return whatsapp.ConBoton(f"{texto}\n\n👉 {url}", texto, BOTON, url)


def _duracion():
    return "1 hora" if MINUTOS == 60 else f"{MINUTOS} minutos"


def puede_recibir(s, token_huella):
    """¿Esta conversación espera un pedido de ESTE link? (si pidió otro link, o ya confirmó, no)"""
    return s is not None and s.get("carta") == token_huella and s["estado"] in ELIGIENDO + EDITABLES


# ---------------------------------------------------------------- lo que ve la página
def nombre_visible(item):
    """"Hawaiana · Porción" en la categoría "Pizza Porción" se muestra como "Hawaiana": el tamaño ya está en el
    título de la sección. Cualquier otro nombre se muestra completo."""
    nombre = item["nombre"]
    if " · " in nombre:
        base, resto = nombre.rsplit(" · ", 1)
        if resto.lower() in (item.get("categoria") or "").lower():
            return base
    return nombre


def datos_de_la_carta(negocio_id, negocio, s):
    """Todo lo que la página necesita, ya calculado con el menú de hoy."""
    agotados = db.agotados(negocio_id)
    sin_ingrediente = db.ingredientes_agotados(negocio_id)
    secciones = []
    for categoria, numeros in textos.categorias(negocio).items():
        productos = []
        for num in numeros:
            item = negocio["menu"][num]
            cambios = ingredientes.cambios_de(negocio, num, sin_ingrediente)
            productos.append({
                "num": num, "nombre": nombre_visible(item), "completo": item["nombre"], "precio": item["precio"],
                "descripcion": item.get("descripcion") or "",
                "agotado": num in agotados,
                "adiciones": [{"nombre": a["nombre"], "precio": a["precio"]} for a in item.get("adiciones") or []],
                "incluidas": item.get("incluidas") or 0,
                "cambio": ingredientes.descripcion_del_cambio(cambios) if cambios else "",
            })
        secciones.append({"nombre": categoria, "productos": productos})
    llevaba = [{"num": num, "cantidad": cant, "adiciones": (s.get("extras") or {}).get(str(num)) or []}
               for num, cant in (s.get("carrito") or {}).items() if num in negocio["menu"]]
    zona = None if s.get("recoger") else zona_de(negocio, s)
    domicilio = {"zona": zona["nombre"], "costo": zona["costo"], "minimo": zona["minimo"]} if zona else None
    return {"secciones": secciones, "carrito": llevaba, "recoger": bool(s.get("recoger")),
            "domicilio": domicilio, "maximo": _maximo(), "vence": _duracion()}


def falta_para_el_minimo(negocio, s, pedido):
    """Si el pedido no alcanza el mínimo del barrio que eligió: el mensaje para la página. Si alcanza: None."""
    zona = None if s.get("recoger") else zona_de(negocio, s)
    if not zona:
        return None
    sub = subtotal(negocio, {**s, "carrito": pedido["carrito"], "extras": pedido["extras"]})
    if sub >= zona["minimo"]:
        return None
    return (f"Para {zona['nombre']} el pedido mínimo es {plata(zona['minimo'])} y llevas {plata(sub)}. "
            "Agrega algo más para seguir.")


def _maximo():
    """El mismo límite por producto que en el chat (vive en flujo, que importa este módulo)."""
    from .flujo import MAX_POR_PRODUCTO
    return MAX_POR_PRODUCTO


# ---------------------------------------------------------------- lo que manda la página
def leer_pedido(negocio_id, negocio, datos):
    """Revisa lo que mandó la página. Devuelve ({"carrito", "extras", "cambios"}, None) o (None, error para mostrar).
    Nunca confía en la página: solo acepta productos que existen y no están agotados, cantidades de 1 al máximo y
    adiciones que existen. Los precios no vienen de la página: los calcula el bot con el menú."""
    lineas = datos.get("items") if isinstance(datos, dict) else None
    if not isinstance(lineas, list) or len(lineas) > MAX_LINEAS:
        return None, "No pudimos leer tu pedido. Recarga la página e inténtalo de nuevo."
    agotados = db.agotados(negocio_id)
    sin_ingrediente = db.ingredientes_agotados(negocio_id)
    maximo = _maximo()
    carrito, extras, cambios = {}, {}, {}
    for linea in lineas:
        if not isinstance(linea, dict):
            return None, "No pudimos leer tu pedido. Recarga la página e inténtalo de nuevo."
        num, cantidad, elegidas = linea.get("num"), linea.get("cantidad"), linea.get("adiciones") or []
        # bool es un int en Python: True no puede colarse como producto 1 ni como cantidad 1
        if type(num) is not int or num not in negocio["menu"] or num in carrito:
            return None, "Uno de los productos ya no está en la carta. Recarga la página."
        item = negocio["menu"][num]
        if num in agotados:
            return None, f"😔 {nombre_visible(item)} se acaba de agotar. Quítalo de tu pedido para seguir."
        if type(cantidad) is not int or not 1 <= cantidad <= maximo:
            return None, f"La cantidad de {nombre_visible(item)} debe ser de 1 a {maximo}."
        adiciones = item.get("adiciones") or []
        if (not isinstance(elegidas, list) or len(elegidas) > len(adiciones)
                or any(type(i) is not int or not 0 <= i < len(adiciones) for i in elegidas)):
            return None, f"Las opciones de {nombre_visible(item)} cambiaron. Recarga la página."
        carrito[num] = cantidad
        if elegidas:
            extras[str(num)] = sorted(set(elegidas))
        cambio = ingredientes.cambios_de(negocio, num, sin_ingrediente)
        if cambio:  # la página le mostró con qué sale hoy: al agregarlo, lo aceptó
            cambios[str(num)] = ingredientes.descripcion_del_cambio(cambio)
    if not carrito:
        return None, "Tu pedido está vacío. Elige al menos un producto."
    return {"carrito": carrito, "extras": extras, "cambios": cambios}, None


def texto_recibido(negocio, s):
    """Lo que el bot le muestra al cliente cuando llega el pedido desde la carta."""
    lineas = ["🛒 *¡Recibí tu pedido!*"]
    for num, cant in s["carrito"].items():
        nombre = textos.nombre_con_extras(negocio["menu"][num]["nombre"], extras_elegidos(negocio, s, num))
        lineas.append(f"• {cant} x {nombre} = {plata(precio_unidad(negocio, s, num) * cant)}")
    lineas.append(f"*Subtotal: {plata(subtotal(negocio, s))}*")
    lineas.append("_Si quieres cambiar algo, escribe *carta*._")
    return "\n".join(lineas)


# ---------------------------------------------------------------- la página
bp = Blueprint("carta", __name__, template_folder="plantillas")


# Límite de intentos: links inventados o pedidos rechazados, por IP (y envíos por link)
VENTANA = 15 * 60
MAX_FALLOS_IP = 30
MAX_ENVIOS_LINK = 20


LINK_NUEVO = "Escríbenos “carta” por WhatsApp y te mandamos uno nuevo (lo que ya elegiste no se pierde)."
YA_RECIBIDO = "Ya recibimos tu pedido. Sigue en WhatsApp para terminarlo; si quieres cambiar algo, escribe “carta”."


def _ip_confiable():
    """La IP del visitante solo sirve si el servidor sabe leerla detrás del proxy (PROXIES_CONFIABLES en Render).
    Sin eso, todos se verían con la IP del proxy y un límite por IP bloquearía la carta para todo el mundo."""
    return os.environ.get("PROXIES_CONFIABLES", "0") not in ("", "0")


def _bloqueado():
    return _ip_confiable() and db.intentos_fallidos(f"carta:{request.remote_addr}", VENTANA) >= MAX_FALLOS_IP


def _fallo():
    if _ip_confiable():
        db.registrar_intento_fallido(f"carta:{request.remote_addr}")


def _buscar(token):
    """(negocio_id, negocio, telefono, sesión, huella) del link, o None si no existe, venció o es de otro pedido."""
    if not TOKEN.fullmatch(token or ""):
        return None
    negocios.refrescar()
    encontrado = db.carta_por_token(huella(token), MINUTOS)
    if encontrado is None or encontrado[0] not in config.NEGOCIOS:
        return None
    negocio_id, telefono = encontrado
    negocio = config.NEGOCIOS[negocio_id]
    if not activa(negocio):
        return None
    return negocio_id, negocio, telefono, db.cargar_sesion(negocio_id, telefono), huella(token)


def _volver(negocio):
    """Link para volver al chat del bot (si el restaurante puso su número en el panel)."""
    return textos.enlace_whatsapp((negocio.get("carta") or {}).get("numero"))


@bp.before_request
def _nonce():
    g.nonce = secrets.token_urlsafe(16)


@bp.after_request
def _seguridad(respuesta):
    # El token va en la dirección: no se manda a otras páginas (Referrer), no se guarda en caché ni lo indexa Google
    respuesta.headers["Content-Security-Policy"] = (
        f"default-src 'none'; script-src 'nonce-{g.nonce}'; style-src 'unsafe-inline'; img-src data:; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
    respuesta.headers["Referrer-Policy"] = "no-referrer"
    respuesta.headers["Cache-Control"] = "no-store"
    respuesta.headers["X-Robots-Tag"] = "noindex"
    respuesta.headers["X-Content-Type-Options"] = "nosniff"
    respuesta.headers["X-Frame-Options"] = "DENY"
    if request.is_secure:
        respuesta.headers["Strict-Transport-Security"] = "max-age=31536000"
    return respuesta


@bp.get("/carta/<token>")
def ver(token):
    if _bloqueado():
        return render_template("carta/aviso.html", titulo="Demasiados intentos", negocio=None,
                               texto="Espera unos minutos e inténtalo de nuevo."), 429
    encontrado = _buscar(token)
    if encontrado is None:
        _fallo()
        return render_template("carta/aviso.html", titulo="Este link ya venció",
                               texto=LINK_NUEVO, negocio=None), 410
    negocio_id, negocio, telefono, s, token_huella = encontrado
    if s is not None and s.get("carta_usada") == token_huella:  # ya lo usó: es de un solo uso
        return render_template("carta/aviso.html", titulo="Ya recibimos tu pedido", negocio=negocio,
                               texto=YA_RECIBIDO,
                               volver=_volver(negocio))
    if s is None or s.get("carta") != token_huella:
        return render_template("carta/aviso.html", titulo="Este link ya venció", negocio=negocio,
                               texto=LINK_NUEVO,
                               volver=_volver(negocio)), 410
    if not puede_recibir(s, token_huella):
        return render_template("carta/aviso.html", titulo="Ya recibimos tu pedido", negocio=negocio,
                               texto=YA_RECIBIDO, volver=_volver(negocio))
    return render_template("carta/carta.html", negocio=negocio, datos=datos_de_la_carta(negocio_id, negocio, s),
                           volver=_volver(negocio), nonce=g.nonce)


def _recibir(negocio_id, telefono, token_huella, pedido):
    """En la fila del cliente: llena su carrito y le escribe por WhatsApp."""
    from . import flujo
    respuesta = flujo.recibir_carta(negocio_id, telefono, token_huella, pedido)
    if respuesta:
        whatsapp.enviar(config.NEGOCIOS[negocio_id]["phone_id"], telefono, respuesta)


@bp.post("/carta/<token>")
def enviar(token):
    if _bloqueado():
        return jsonify(error="Demasiados intentos. Espera unos minutos e inténtalo de nuevo."), 429
    encontrado = _buscar(token)
    if encontrado is None:
        _fallo()
        return jsonify(error="Este link ya venció. " + LINK_NUEVO), 410
    negocio_id, negocio, telefono, s, token_huella = encontrado
    if s is not None and s.get("carta_usada") == token_huella:  # lo envió dos veces (o volvió atrás)
        return jsonify(error=YA_RECIBIDO, volver=_volver(negocio)), 409
    if not puede_recibir(s, token_huella):
        return jsonify(error="Este link ya venció. " + LINK_NUEVO), 410
    envios = f"carta-envio:{token_huella}"
    if db.intentos_fallidos(envios, VENTANA) >= MAX_ENVIOS_LINK:
        return jsonify(error="Demasiados intentos con este link. Escríbenos “carta” por WhatsApp."), 429
    db.registrar_intento_fallido(envios)
    pedido, error = leer_pedido(negocio_id, negocio, request.get_json(silent=True))
    error = error or falta_para_el_minimo(negocio, s, pedido)
    if error:
        return jsonify(error=error), 400
    # En la fila del cliente, como sus mensajes: así no se cruza con algo que esté escribiendo en ese momento
    cola.encolar(telefono, _recibir, negocio_id, telefono, token_huella, pedido)
    return jsonify(ok=True, volver=_volver(negocio))


def registrar(app):
    app.register_blueprint(bp)
