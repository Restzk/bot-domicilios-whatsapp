"""WHATSAPP: hablar con la WhatsApp Cloud API de Meta (enviar mensajes e identificar el negocio)."""
import logging
import os
import re

from . import config

log = logging.getLogger("domicilios")
GRAPH_VERSION = os.environ.get("GRAPH_VERSION", "v23.0")  # Meta retira versiones viejas: revísala cada año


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
    """Manda un mensaje de texto desde el número del negocio (phone_id) a una persona (to)."""
    return _mandar(phone_id, to, {"type": "text", "text": {"body": texto}})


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
