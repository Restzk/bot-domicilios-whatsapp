"""WHATSAPP: hablar con la WhatsApp Cloud API de Meta (enviar mensajes e identificar el negocio)."""
import logging
import os
import re

from . import config

log = logging.getLogger("domicilios")
GRAPH_VERSION = os.environ.get("GRAPH_VERSION", "v23.0")  # Meta retira versiones viejas: revísala cada año

# Límites de WhatsApp para las listas para tocar: si se pasan, Meta rechaza el mensaje
MAX_FILAS = 10
MAX_TITULO = 24
MAX_DESCRIPCION = 72
MAX_CUERPO = 1024
MAX_BOTON = 20
BOTON_LISTA = "Ver menú"


def _recortar(texto, maximo):
    return texto if len(texto) <= maximo else texto[:maximo - 1] + "…"


def fila(fila_id, titulo, descripcion=""):
    """Una opción de una lista para tocar. El id es lo que nos devuelve Meta cuando el cliente la toca."""
    datos = {"id": fila_id, "title": _recortar(titulo, MAX_TITULO)}
    if descripcion:
        datos["description"] = _recortar(descripcion, MAX_DESCRIPCION)
    return datos


class ConLista(str):
    """Un mensaje que se puede mostrar como lista para tocar. Sigue siendo texto normal con todas las opciones
    numeradas: es lo que se manda si la lista no se puede enviar y lo que usa el simulador.
    "cuerpo" es lo que se ve encima del botón de la lista. "aviso" + mensaje conserva la lista.
    "boton" es el texto del botón que abre la lista (máximo 20 letras para Meta)."""

    def __new__(cls, texto, cuerpo, filas, boton=BOTON_LISTA):
        mensaje = super().__new__(cls, texto)
        mensaje.cuerpo = cuerpo
        mensaje.filas = filas
        mensaje.boton = _recortar(boton, MAX_BOTON)
        return mensaje

    def __radd__(self, antes):
        return ConLista(antes + str(self), antes + self.cuerpo, self.filas, self.boton)

    def con_texto(self, texto, cuerpo):
        """La misma lista, pero con otro mensaje (p. ej. "Agregado, ¿algo más?")."""
        return ConLista(texto, cuerpo, self.filas, self.boton)


class ConBoton(str):
    """Un mensaje con un botón que abre un link (la carta virtual). Sigue siendo texto normal con el link escrito:
    es lo que se manda si el botón no se puede enviar. "cuerpo" es lo que se ve encima del botón.
    "aviso" + mensaje conserva el botón."""

    def __new__(cls, texto, cuerpo, boton, url, previo=""):
        mensaje = super().__new__(cls, texto)
        mensaje.cuerpo = cuerpo
        mensaje.boton = _recortar(boton, MAX_BOTON)
        mensaje.url = url
        mensaje.previo = previo  # lo que va antes (p. ej. el saludo con el aviso de datos)
        return mensaje

    def __radd__(self, antes):
        return ConBoton(antes + str(self), self.cuerpo, self.boton, self.url, antes + self.previo)


class ConBotones(str):
    """Un mensaje con hasta 3 botones para tocar (el saludo: Domicilio / Recoger / Hablar con alguien).
    Sigue siendo el texto con las opciones numeradas: es lo que se manda si Meta no acepta los botones.
    botones: [(id, título)]. Al tocar uno, llega su id como si el cliente lo hubiera escrito."""

    def __new__(cls, texto, cuerpo, botones):
        mensaje = super().__new__(cls, texto)
        mensaje.cuerpo = cuerpo
        mensaje.botones = [(i, _recortar(titulo, MAX_BOTON)) for i, titulo in botones[:3]]
        return mensaje

    def __radd__(self, antes):
        return ConBotones(antes + str(self), antes + self.cuerpo, self.botones)


# Un sticker es el id de un archivo ya subido a Meta (solo números) o un link https a una imagen .webp
# (WhatsApp exige .webp de 512×512 px: hasta 100 KB si es quieto, 500 KB si es animado)
STICKER = re.compile(r"[0-9]{5,25}|https://[^\s<>\"']{4,300}\.webp")


class ConSticker(str):
    """Un mensaje que va precedido de un sticker (el saludo). Sigue siendo el mismo texto: si el sticker no se puede
    mandar, el mensaje llega igual. "base" es el mensaje de verdad (puede ser una ConLista)."""

    def __new__(cls, base, sticker):
        mensaje = super().__new__(cls, str(base))
        mensaje.base = base
        mensaje.sticker = sticker
        return mensaje


def con_sticker(mensaje, sticker):
    """El mensaje con su sticker delante, solo si el sticker tiene un formato válido (si no, el mensaje tal cual)."""
    return ConSticker(mensaje, sticker) if sticker and STICKER.fullmatch(str(sticker)) else mensaje


def negocio_por_phone_id(phone_id):
    """Cada negocio tiene su propio número de WhatsApp. Meta nos dice cuál recibió el mensaje."""
    if not phone_id:
        return None
    for nid, n in config.NEGOCIOS.items():
        if n["phone_id"] == phone_id:
            return nid
    return None


_sesion_http = None


def telefono_oculto(tel):
    """573001234567 -> 57300***4567, para no dejar teléfonos completos en los logs."""
    return f"{tel[:5]}***{tel[-4:]}" if tel and len(tel) > 9 else "***"


def _http():
    """Una sola conexión reutilizable con Meta: evita repetir el saludo TLS en cada mensaje.
    requests se importa aquí para que el simulador funcione sin esta librería."""
    global _sesion_http
    if _sesion_http is None:
        import requests
        _sesion_http = requests.Session()
    return _sesion_http


def _token():
    token = os.environ.get("WHATSAPP_TOKEN")
    if not token:
        log.error("Falta WHATSAPP_TOKEN: no se puede hablar con WhatsApp")
    return token


def _mandar(phone_id, to, contenido):
    """Manda un mensaje (texto, imagen...) desde el número del negocio. Devuelve True si Meta lo aceptó."""
    token = _token()
    if not token:
        return False
    import requests
    try:
        r = _http().post(
            f"https://graph.facebook.com/{GRAPH_VERSION}/{phone_id}/messages",
            headers={"Authorization": f"Bearer {token}"},
            json={"messaging_product": "whatsapp", "to": to, **contenido},
            timeout=10,
        )
    except requests.RequestException as e:
        log.error("No se pudo enviar el WhatsApp a %s: %r", telefono_oculto(to), e)
        return False
    if not r.ok:
        # Causas típicas: token vencido, pasaron más de 24 h desde el último mensaje de esa persona, número inválido
        log.error("Meta rechazó el WhatsApp a %s: %s %s", telefono_oculto(to), r.status_code, r.text[:300])
        return False
    return True


def enviar(phone_id, to, texto):
    """Manda un mensaje desde el número del negocio (phone_id) a una persona (to).
    Si trae lista para tocar la manda así; si Meta no la acepta, manda el texto con las opciones numeradas.
    Si trae sticker (el saludo), primero va el sticker; si el sticker falla, el texto sale igual."""
    if isinstance(texto, ConSticker):
        clave = "id" if texto.sticker.isdigit() else "link"
        _mandar(phone_id, to, {"type": "sticker", "sticker": {clave: texto.sticker}})
        texto = texto.base
    if isinstance(texto, ConLista) and _enviar_lista(phone_id, to, texto):
        return True
    if isinstance(texto, ConBoton) and _enviar_boton(phone_id, to, texto):
        return True
    if isinstance(texto, ConBotones) and _enviar_botones(phone_id, to, texto):
        return True
    return _mandar(phone_id, to, {"type": "text", "text": {"body": str(texto)}})


def _enviar_boton(phone_id, to, mensaje):
    """Todo en un mensaje con el botón; si no cabe (el saludo es largo), lo de antes va primero como texto."""
    if len(mensaje.cuerpo) > MAX_CUERPO:
        return False
    cuerpo = mensaje.previo + mensaje.cuerpo
    if len(cuerpo) > MAX_CUERPO:
        if not _mandar(phone_id, to, {"type": "text", "text": {"body": mensaje.previo.rstrip()}}):
            return False
        cuerpo = mensaje.cuerpo
        if not _mandar_boton(phone_id, to, cuerpo, mensaje):  # el saludo ya salió: solo falta el link
            _mandar(phone_id, to, {"type": "text", "text": {"body": f"{cuerpo}\n\n👉 {mensaje.url}"}})
        return True
    return _mandar_boton(phone_id, to, cuerpo, mensaje)


def _mandar_boton(phone_id, to, cuerpo, mensaje):
    return _mandar(phone_id, to, {"type": "interactive", "interactive": {
        "type": "cta_url",
        "body": {"text": cuerpo},
        "action": {"name": "cta_url", "parameters": {"display_text": mensaje.boton, "url": mensaje.url}},
    }})


def _enviar_botones(phone_id, to, mensaje):
    if not mensaje.botones or len(mensaje.cuerpo) > MAX_CUERPO:
        return False
    return _mandar(phone_id, to, {"type": "interactive", "interactive": {
        "type": "button",
        "body": {"text": mensaje.cuerpo},
        "action": {"buttons": [{"type": "reply", "reply": {"id": i, "title": titulo}}
                               for i, titulo in mensaje.botones]},
    }})


def _enviar_lista(phone_id, to, mensaje):
    if not mensaje.filas or len(mensaje.cuerpo) > MAX_CUERPO:
        return False
    return _mandar(phone_id, to, {"type": "interactive", "interactive": {
        "type": "list",
        "body": {"text": mensaje.cuerpo},
        "action": {"button": mensaje.boton, "sections": [{"title": _recortar(mensaje.boton, MAX_TITULO),
                                                          "rows": mensaje.filas}]},
    }})


def enviar_plantilla(phone_id, to, nombre, idioma, parametros):
    """Manda una plantilla aprobada por Meta. Es la única forma de escribirle a alguien que no le
    ha escrito al bot en las últimas 24 horas. Meta rechaza parámetros con saltos de línea,
    tabulaciones o más de 4 espacios seguidos, así que aquí se limpian."""
    limpios = []
    for p in parametros:
        p = re.sub(r"\s+", " ", str(p).replace("\n", " · ")).strip()
        limpios.append(p[:900] or "-")
    return _mandar(phone_id, to, {"type": "template", "template": {
        "name": nombre, "language": {"code": idioma},
        "components": [{"type": "body", "parameters": [{"type": "text", "text": p} for p in limpios]}],
    }})


def reenviar_imagen(phone_id, to, media_id, texto):
    """Reenvía una imagen que nos mandó un cliente (p. ej. el comprobante) al dueño.
    Un número conectado a la Cloud API no ve los chats en la app de WhatsApp, así que el dueño
    solo ve la captura si se la reenviamos. Meta no deja reusar el id: hay que descargarla y subirla."""
    token = _token()
    if not token:
        return False
    import requests
    http = _http()
    auth = {"Authorization": f"Bearer {token}"}
    base = f"https://graph.facebook.com/{GRAPH_VERSION}"
    try:
        info = http.get(f"{base}/{media_id}", headers=auth, timeout=10)
        info.raise_for_status()
        info = info.json()
        mime = info.get("mime_type", "image/jpeg")
        if not mime.startswith("image/"):
            return False
        archivo = http.get(info["url"], headers=auth, timeout=20)
        archivo.raise_for_status()
        if len(archivo.content) > 5 * 1024 * 1024:  # límite de imágenes de WhatsApp
            return False
        subida = http.post(f"{base}/{phone_id}/media", headers=auth, timeout=20,
                               data={"messaging_product": "whatsapp", "type": mime},
                               files={"file": ("comprobante", archivo.content, mime)})
        subida.raise_for_status()
        nuevo_id = subida.json()["id"]
    except (requests.RequestException, KeyError, ValueError) as e:
        log.error("No se pudo reenviar la imagen %s: %r", media_id, e)
        return False
    return _mandar(phone_id, to, {"type": "image", "image": {"id": nuevo_id, "caption": texto[:1000]}})
