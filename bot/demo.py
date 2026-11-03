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

from . import antispam, config, db, dueno, flujo, negocios, pagos, textos, whatsapp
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


def negocio_demo():
    """El restaurante de la demostración: abierto 24 horas, todos los días, para que nunca salga "cerrado"."""
    return {
        "nombre": "Burger & Pizza La Esquina",
        "emoji": "🍔",
        "phone_id": "DEMO",
        "dueno_telefono": TEL_DUENO,
        "plantilla_aviso": None,
        "plantilla_idioma": "es",
        "zona_horaria": "America/Bogota",
        "politica_datos": None,
        "prefijo_env": "DEMO",
        "menu": {
            1: {"nombre": "Hamburguesa clásica", "precio": 22000},
            2: {"nombre": "Hamburguesa doble queso", "precio": 28000},
            3: {"nombre": "Pizza hawaiana personal", "precio": 24000},
            4: {"nombre": "Pizza pepperoni personal", "precio": 26000},
            5: {"nombre": "Papas a la francesa", "precio": 8000},
            6: {"nombre": "Gaseosa 400 ml", "precio": 4500},
            7: {"nombre": "Limonada de coco", "precio": 9000},
        },
        "horario": {d: ("00:00", "00:00") for d in range(7)},  # cierre <= apertura = abierto todo el día
        "zonas": {
            1: {"nombre": "Chapinero", "costo": 4000, "minimo": 15000},
            2: {"nombre": "Teusaquillo", "costo": 5000, "minimo": 20000},
            3: {"nombre": "Usaquén", "costo": 7000, "minimo": 30000},
        },
        "pagos": {
            "efectivo": True,
            "transferencia": "Nequi 300 000 0000 a nombre de La Esquina (cuenta de ejemplo)",
            "link": {"minutos_expira": 30},
        },
    }


# ---------------------------------------------------------------- buzón (reemplaza a WhatsApp)
def _guardar(chat, de, texto):
    with _candado:
        _buzon.append({"id": next(_ids), "chat": chat, "de": de, "texto": _links_de_pago(texto),
                       "hora": datetime.now().strftime("%H:%M")})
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


def conectar_buzon():
    """Hace que todo lo que el bot "manda por WhatsApp" quede en el buzón de la demo."""
    if not _originales:
        _originales.update(enviar=whatsapp.enviar, reenviar_imagen=whatsapp.reenviar_imagen,
                           enviar_plantilla=whatsapp.enviar_plantilla)
    whatsapp.enviar, whatsapp.reenviar_imagen, whatsapp.enviar_plantilla = _enviar, _reenviar_imagen, _plantilla


def desconectar_buzon():
    """Deja WhatsApp como estaba (lo usan las pruebas)."""
    for nombre, funcion in _originales.items():
        setattr(whatsapp, nombre, funcion)


def reiniciar():
    """Deja la demo como nueva: sin pedidos, sin conversaciones y con el menú original."""
    db.reiniciar_negocio(NEGOCIO, (TEL_CLIENTE, TEL_DUENO))
    negocios.guardar(NEGOCIO, negocio_demo())
    with _candado:
        _buzon.clear()


def registrar(app):
    conectar_buzon()
    if NEGOCIO not in config.NEGOCIOS:
        negocios.guardar(NEGOCIO, negocio_demo())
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


@bp.post("/cliente")
def cliente():
    texto = (request.get_json(silent=True) or {}).get("texto", "").strip()[:flujo.MAX_TEXTO]
    if texto and _cliente_escribe(texto):
        _guardar("cliente", "bot", flujo.handle_message(NEGOCIO, TEL_CLIENTE, texto))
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
    texto = (request.get_json(silent=True) or {}).get("texto", "").strip()[:flujo.MAX_TEXTO]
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
                _guardar("cliente", "bot", textos.texto_resultado_pago(cambio))
        # Después de pagar se vuelve a la página con GET: recargarla no muestra "¿reenviar formulario?"
        return redirect(url_for("demo.pagar", referencia=referencia))
    negocio = config.NEGOCIOS[NEGOCIO]
    domicilio = next((z["costo"] for z in negocio["zonas"].values() if z["nombre"] == pedido["zona"]), None)
    return render_template("demo/pagar.html", pedido=pedido, negocio=negocio, valor=plata(pedido["total"]),
                           domicilio=plata(domicilio) if domicilio is not None else None)
