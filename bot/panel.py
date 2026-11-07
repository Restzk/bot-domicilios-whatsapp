"""
PANEL WEB: la página donde cada restaurante ve sus pedidos y cambia menú, precios, zonas y horario.
  https://TU-DOMINIO/panel        (la clave se crea con: python admin.py clave <negocio>)

Seguridad:
- Claves guardadas solo como hash (werkzeug), y bloqueo tras varios intentos fallidos por IP y por negocio.
- Cookie de sesión firmada con PANEL_SECRET_KEY, solo por HTTPS, inaccesible para JavaScript.
- Cada formulario lleva un token anti-CSRF: otra página no puede enviar formularios en nombre del dueño.
- Cada restaurante solo ve y toca lo suyo (el negocio sale de la sesión, nunca de la URL).
- El phone_id de WhatsApp y el prefijo de las llaves NO se editan aquí (solo con admin.py telefono): si un dueño
  pudiera cambiarlos, podría quedarse con los mensajes de otro restaurante.
Sin PANEL_SECRET_KEY el panel queda apagado.
"""
import copy
import json
import logging
import os
import re
import secrets
import time
from datetime import timedelta
from functools import wraps

from flask import (Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, session,
                   url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from . import config, db, dueno, negocios, pagos, whatsapp
from .calculos import plata

log = logging.getLogger("domicilios")
SESION_MAXIMA = 16 * 3600  # segundos: la pantalla en vivo mantiene viva la sesión, pero al terminar el turno se cierra
bp = Blueprint("panel", __name__, url_prefix="/panel", template_folder="plantillas",
               static_folder="estaticos", static_url_path="/estaticos")
VENTANA_INTENTOS = 15 * 60     # los intentos fallidos se cuentan en esta ventana (segundos)
INTENTOS_MAX_IP = 5            # por dirección IP: frena a quien prueba claves desde un lugar
INTENTOS_MAX_NEGOCIO = 10      # por negocio: frena a quien ataca un restaurante desde muchas IP
                               # (más alto, para que un atacante no deje sin panel al dueño tan fácil)
ACCIONES = ("pagado", "rechazar", "salio", "cancelar", "devuelto")
# Cómo se le muestran al dueño los estados internos (en vez de "APROBADO · EN_CAMINO")
NOMBRE_METODO = {"efectivo": "💵 Efectivo", "transferencia": "🏦 Transferencia", "link": "💳 Link de pago"}
NOMBRE_ESTADO = {"CONTRA_ENTREGA": "Se cobra al entregar", "PENDIENTE": "⏳ Esperando pago", "APROBADO": "✅ Pagado",
                 "REVISAR": "⚠️ Revisar el pago", "RECHAZADO": "❌ Pago rechazado", "EXPIRADO": "Link vencido"}
NOMBRE_ENTREGA = {"EN_CAMINO": "🛵 En camino", "CANCELADO": "🚫 Cancelado"}
HORA = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
MAX_CATEGORIA = whatsapp.MAX_TITULO  # para que el nombre se vea completo en la lista para tocar
_HASH_FALSO = generate_password_hash(secrets.token_urlsafe(16))  # para negocios que no existen (ver entrar)


def registrar(app):
    """Conecta el panel a la app de Flask con una configuración de cookies segura."""
    secreto = os.environ.get("PANEL_SECRET_KEY")
    if config.secreto_debil(secreto):
        log.error("PANEL_SECRET_KEY falta o es débil (mínimo %s caracteres aleatorios): el panel queda apagado.",
                  config.MIN_SECRETO)
        secreto = None
    app.config.update(
        SECRET_KEY=secreto,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("PANEL_COOKIE_SEGURA", "1") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    )
    app.register_blueprint(bp)


# ---------------------------------------------------------------- seguridad
@bp.before_request
def antes():
    if not current_app.config.get("SECRET_KEY"):
        return "Panel desactivado: falta la variable PANEL_SECRET_KEY o es demasiado corta.", 503
    negocios.refrescar()
    if request.method == "POST":
        enviado = request.form.get("csrf", "")
        if not session.get("csrf") or not secrets.compare_digest(enviado, session["csrf"]):
            abort(400, "Formulario vencido. Recarga la página e inténtalo de nuevo.")


@bp.after_request
def cabeceras(respuesta):
    respuesta.headers["X-Frame-Options"] = "DENY"  # nadie puede meter el panel dentro de otra página
    respuesta.headers["X-Content-Type-Options"] = "nosniff"
    respuesta.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'"
    respuesta.headers["Cache-Control"] = "no-store"  # los pedidos tienen datos personales
    if current_app.config.get("SESSION_COOKIE_SECURE"):
        # El navegador recuerda por un año que este sitio va solo por HTTPS (nunca baja a HTTP sin cifrar)
        respuesta.headers["Strict-Transport-Security"] = "max-age=31536000"
    return respuesta


@bp.app_context_processor
def para_plantillas():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return {"csrf": session["csrf"], "plata": plata}


@bp.app_template_filter("fromjson")
def _fromjson(texto):
    return json.loads(texto)


def _huella(clave_hash):
    """Un pedacito del hash de la clave, guardado en la sesión: si la clave cambia, la sesión deja de valer."""
    return clave_hash[-16:] if clave_hash else None


def requiere_entrar(vista):
    @wraps(vista)
    def envoltura(*args, **kwargs):
        negocio_id = session.get("negocio_id")
        huella = session.get("huella")
        # Si cambiaron la clave del restaurante (p. ej. se fue un empleado), las sesiones viejas se cierran solas.
        # Un negocio sin clave nunca entra (huella vacía), salvo el de la demostración con DEMO=1.
        clave_ok = huella is not None and huella == _huella(db.clave_panel(negocio_id))
        es_demo = session.get("demo") is True and negocio_id == "demo" and os.environ.get("DEMO") == "1"
        # Aunque la pantalla siga abierta, la sesión dura como mucho SESION_MAXIMA desde que se puso la clave
        vigente = time.time() - session.get("inicio", 0) < SESION_MAXIMA
        if negocio_id not in config.NEGOCIOS or not ((clave_ok and vigente) or es_demo):
            session.clear()
            return redirect(url_for("panel.entrar"))
        return vista(negocio_id, config.NEGOCIOS[negocio_id], *args, **kwargs)
    return envoltura


def _bloqueado(clave_ip, clave_negocio):
    """Los intentos se guardan en la base (no en memoria) para que todos los procesos del servidor
    cuenten los mismos, y la IP es la real del visitante gracias a ProxyFix (ver app.py)."""
    return (db.intentos_fallidos(clave_ip, VENTANA_INTENTOS) >= INTENTOS_MAX_IP
            or db.intentos_fallidos(clave_negocio, VENTANA_INTENTOS) >= INTENTOS_MAX_NEGOCIO)


# ---------------------------------------------------------------- entrar / salir
@bp.route("/entrar", methods=["GET", "POST"])
def entrar():
    if request.method == "POST":
        negocio_id = request.form.get("negocio", "").strip().lower()[:60]
        clave_ip, clave_negocio = f"ip:{request.remote_addr or '?'}", f"negocio:{negocio_id}"
        if _bloqueado(clave_ip, clave_negocio):
            flash("Demasiados intentos. Espera 15 minutos.")
            return render_template("panel/entrar.html"), 429
        clave_hash = db.clave_panel(negocio_id)
        # Se compara siempre contra algún hash, exista o no el negocio: así la respuesta tarda lo mismo y
        # nadie puede adivinar qué negocios existen midiendo el tiempo
        clave_ok = check_password_hash(clave_hash or _HASH_FALSO, request.form.get("clave", ""))
        if clave_hash and clave_ok:
            db.borrar_intentos(clave_ip, clave_negocio)
            session.clear()  # sesión nueva al entrar: evita reusar una sesión anterior
            session.permanent = True
            session["negocio_id"] = negocio_id
            session["huella"] = _huella(clave_hash)
            session["inicio"] = time.time()
            session["csrf"] = secrets.token_urlsafe(32)
            return redirect(url_for("panel.inicio"))
        db.registrar_intento_fallido(clave_ip, clave_negocio)
        flash("Negocio o clave incorrectos.")  # mismo mensaje en ambos casos: no revela qué negocios existen
    return render_template("panel/entrar.html")


@bp.post("/salir")
def salir():
    session.clear()
    return redirect(url_for("panel.entrar"))


# ---------------------------------------------------------------- pedidos
def _datos_pedidos(negocio_id, negocio):
    return dict(negocio=negocio, pedidos=db.pedidos_por_atender(negocio_id, 50),
                personas=db.pendientes_persona(negocio_id), devoluciones=db.pedidos_por_devolver(negocio_id), pausado=db.esta_pausado(negocio_id), resumen=dueno.resumen(negocio_id, negocio, "hoy"),
                acciones=ACCIONES, esperando_pago=db.ESPERANDO_PAGO, vendido=db.VENDIDO,
                nombre_metodo=NOMBRE_METODO, nombre_estado=NOMBRE_ESTADO, nombre_entrega=NOMBRE_ENTREGA)


def _responder(mensaje):
    """La pantalla en vivo recibe el mensaje sin recargar, porque recargar apagaría el sonido de los pedidos."""
    if request.headers.get("X-Panel-Vivo"):
        return jsonify(mensaje=mensaje)
    flash(mensaje)
    return redirect(url_for("panel.inicio"))


@bp.get("/")
@requiere_entrar
def inicio(negocio_id, negocio):
    pagos.expirar_pedidos_vencidos()  # que no aparezcan como pendientes links que ya vencieron
    return render_template("panel/pedidos.html", **_datos_pedidos(negocio_id, negocio))


@bp.get("/pedidos/vivo")
@requiere_entrar
def pedidos_vivo(negocio_id, negocio):
    """Lo que la pantalla de pedidos pide cada pocos segundos para mostrar lo nuevo sin recargar."""
    pagos.expirar_si_toca()  # aquí no en cada consulta: esto se llama muy seguido y revisa todos los negocios
    return render_template("panel/_pedidos.html", **_datos_pedidos(negocio_id, negocio))


@bp.post("/pedidos/<int:pedido_id>/<accion>")
@requiere_entrar
def accion_pedido(negocio_id, negocio, pedido_id, accion):
    if accion not in ACCIONES:
        abort(404)
    # Mismas reglas que los comandos por WhatsApp: una sola lógica para los dos paneles
    resultado = dueno.manejar(negocio_id, negocio, f"{accion} {pedido_id}")
    if resultado is None:  # número de pedido fuera de rango (manejar no lo reconoce como comando)
        abort(404)
    respuesta, avisos = resultado
    dueno.enviar_avisos(negocio, avisos)
    return _responder(respuesta)


@bp.post("/personas/<int:peticion_id>/atendida")
@requiere_entrar
def persona_atendida(negocio_id, negocio, peticion_id):
    if not db.atender_persona(negocio_id, peticion_id):
        abort(404)
    return _responder("✅ Listo, cliente atendido.")


@bp.post("/pausa")
@requiere_entrar
def pausa(negocio_id, negocio):
    pausado = not db.esta_pausado(negocio_id)
    db.pausar(negocio_id, pausado)
    return _responder("⏸️ Bot en pausa: no toma pedidos nuevos." if pausado else "▶️ El bot vuelve a tomar pedidos.")


# ---------------------------------------------------------------- menú
def _entero(texto, minimo, maximo):
    """Número entero dentro de un rango, o None. Acepta "28.000" o "28000"."""
    limpio = re.sub(r"[.\s$]", "", texto or "")
    return int(limpio) if limpio.isdecimal() and minimo <= int(limpio) <= maximo else None


def _texto(valor, maximo):
    limpio = " ".join((valor or "").split())
    return limpio if 1 <= len(limpio) <= maximo else None


def _leer_producto(form, sufijo):
    """Un producto del formulario del menú, o None si algo está mal. La categoría es opcional."""
    nombre = _texto(form.get(f"nombre_{sufijo}"), 60)
    precio = _entero(form.get(f"precio_{sufijo}"), 0, 10_000_000)
    categoria = " ".join((form.get(f"categoria_{sufijo}") or "").split())
    if nombre is None or precio is None or len(categoria) > MAX_CATEGORIA:
        return None
    producto = {"nombre": nombre, "precio": precio}
    if categoria:
        producto["categoria"] = categoria
    return producto


@bp.route("/menu", methods=["GET", "POST"])
@requiere_entrar
def menu(negocio_id, negocio):
    if request.method == "POST":
        nuevo = copy.deepcopy(negocio)
        errores = []
        agotados = {}  # producto -> agotado; se aplica solo si todo el formulario está bien
        for num in list(nuevo["menu"]):
            if request.form.get(f"borrar_{num}"):
                del nuevo["menu"][num]
                agotados[num] = False
                continue
            producto = _leer_producto(request.form, f"{num}")
            if producto is None:
                errores.append(f"Producto {num}: revisa el nombre, el precio y la categoría (máximo {MAX_CATEGORIA} letras).")
                continue
            nuevo["menu"][num] = producto
            agotados[num] = bool(request.form.get(f"agotado_{num}"))
        if request.form.get("nombre_nuevo"):
            producto = _leer_producto(request.form, "nuevo")
            if producto is None:
                errores.append(f"Producto nuevo: revisa el nombre, el precio y la categoría (máximo {MAX_CATEGORIA} letras).")
            else:
                nuevo["menu"][max(nuevo["menu"], default=0) + 1] = producto
        if not nuevo["menu"]:
            errores.append("El menú no puede quedar vacío.")
        if errores:
            for e in errores:
                flash(e)
        else:
            negocios.guardar(negocio_id, nuevo)
            for num, agotado in agotados.items():
                db.marcar_agotado(negocio_id, num, agotado)
            flash("✅ Menú guardado. Los clientes ya lo ven así.")
        return redirect(url_for("panel.menu"))
    return render_template("panel/menu.html", negocio=negocio, agotados=db.agotados(negocio_id))


# ---------------------------------------------------------------- datos del negocio
@bp.route("/negocio", methods=["GET", "POST"])
@requiere_entrar
def datos_negocio(negocio_id, negocio):
    if request.method == "POST":
        nuevo, errores = _leer_formulario_negocio(negocio, request.form)
        if errores:
            for e in errores:
                flash(e)
        else:
            negocios.guardar(negocio_id, nuevo)
            if nuevo["dueno_telefono"] != negocio.get("dueno_telefono"):
                db.bloquear_dueno(negocio_id)  # el número nuevo también tiene que poner el PIN
            flash("✅ Datos guardados.")
        return redirect(url_for("panel.datos_negocio"))
    return render_template("panel/negocio.html", negocio=negocio, dias=config.DIAS, config_tiempo=config.TIEMPO_ENTREGA)


def _leer_formulario_negocio(negocio, form):
    """Devuelve (negocio_actualizado, errores). Valida todo antes de guardar nada."""
    nuevo = copy.deepcopy(negocio)
    errores = []

    nombre = _texto(form.get("nombre"), 60)
    if nombre is None:
        errores.append("El nombre no puede estar vacío.")
    else:
        nuevo["nombre"] = nombre
    nuevo["emoji"] = (form.get("emoji") or "🍽️").strip()[:4] or "🍽️"

    tel = re.sub(r"\D", "", form.get("dueno_telefono", ""))
    if tel and not 10 <= len(tel) <= 15:
        errores.append("El WhatsApp del dueño debe tener indicativo y número, ej: 573001234567.")
    nuevo["dueno_telefono"] = tel or None
    local = re.sub(r"\D", "", form.get("telefono_local", ""))
    if local and not 7 <= len(local) <= 15:
        errores.append("El teléfono del local debe tener entre 7 y 15 números.")
    nuevo["telefono_local"] = local or None
    nuevo["tiempo_entrega"] = _texto(form.get("tiempo_entrega"), 30) or config.TIEMPO_ENTREGA
    nuevo["plantilla_aviso"] = _texto(form.get("plantilla_aviso"), 60)
    politica = (form.get("politica_datos") or "").strip()
    if politica and not re.fullmatch(r"https://[^\s<>\"]{4,300}", politica):
        errores.append("El link de la política de datos debe empezar por https://")
    nuevo["politica_datos"] = politica or None

    # Pagos
    nuevo["pagos"]["efectivo"] = bool(form.get("efectivo"))
    transferencia = _texto(form.get("transferencia"), 200)
    if transferencia:
        nuevo["pagos"]["transferencia"] = transferencia
    else:
        nuevo["pagos"].pop("transferencia", None)  # vacío = desactivada
    minutos = _entero(form.get("minutos_expira"), 5, 120)
    if minutos is None:
        errores.append("La duración del link de pago debe estar entre 5 y 120 minutos.")
    else:
        nuevo["pagos"].setdefault("link", {})["minutos_expira"] = minutos

    # Horario
    horario = {}
    for d in range(7):
        if form.get(f"cerrado_{d}"):
            continue
        abre, cierra = form.get(f"abre_{d}", ""), form.get(f"cierra_{d}", "")
        if not HORA.fullmatch(abre) or not HORA.fullmatch(cierra):
            errores.append(f"{config.DIAS[d]}: escribe las horas como HH:MM (24 horas), o marca cerrado.")
            continue
        horario[d] = (abre, cierra)
    nuevo["horario"] = horario

    # Zonas
    zonas = {}
    for num, zona in negocio["zonas"].items():
        if form.get(f"zona_borrar_{num}"):
            continue
        fila = _leer_zona(form, f"zona_{{}}_{num}")
        if fila is None:
            errores.append(f"Zona {zona['nombre']}: revisa nombre, costo y mínimo.")
            continue
        zonas[num] = fila
    if form.get("zona_nombre_nueva"):
        fila = _leer_zona(form, "zona_{}_nueva")
        if fila is None:
            errores.append("Zona nueva: revisa nombre, costo y mínimo.")
        else:
            zonas[max(zonas, default=0) + 1] = fila
    if not zonas:
        errores.append("Debe quedar al menos una zona de entrega.")
    nuevo["zonas"] = zonas
    if not any([nuevo["pagos"].get("efectivo"), nuevo["pagos"].get("transferencia")]) and \
            not all(nuevo["pagos"].get("link", {}).get(k) for k in negocios.LLAVES_WOMPI):
        errores.append("Debe quedar al menos una forma de pago activa.")
    return nuevo, errores


def _leer_zona(form, patron):
    nombre = _texto(form.get(patron.format("nombre")), 40)
    costo = _entero(form.get(patron.format("costo")), 0, 1_000_000)
    minimo = _entero(form.get(patron.format("minimo")), 0, 10_000_000)
    if nombre is None or costo is None or minimo is None:
        return None
    return {"nombre": nombre, "costo": costo, "minimo": minimo}
