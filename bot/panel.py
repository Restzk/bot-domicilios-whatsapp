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

from . import cola, config, db, dueno, flujo, fudo, horario, ingredientes, negocios, pagos, textos, whatsapp
from . import zonas as zonas_entrega  # "zonas" se usa como variable dentro del formulario del negocio
from .calculos import leer_ubicacion, plata, usa_gps

log = logging.getLogger("domicilios")
SESION_MAXIMA = 16 * 3600  # segundos: la pantalla en vivo mantiene viva la sesión, pero al terminar el turno se cierra
bp = Blueprint("panel", __name__, url_prefix="/panel", template_folder="plantillas",
               static_folder="estaticos", static_url_path="/estaticos")
VENTANA_INTENTOS = 15 * 60     # los intentos fallidos se cuentan en esta ventana (segundos)
INTENTOS_MAX_IP = 5            # por dirección IP: frena a quien prueba claves desde un lugar
INTENTOS_MAX_NEGOCIO = 10      # por negocio: frena a quien ataca un restaurante desde muchas IP
                               # (más alto, para que un atacante no deje sin panel al dueño tan fácil)
ACCIONES = ("pagado", "rechazar", "salio", "entregado", "cancelar", "devuelto")
# Cómo se le muestran al dueño los estados internos (en vez de "APROBADO · EN_CAMINO")
NOMBRE_METODO = {"efectivo": "💵 Efectivo", "tarjeta_entrega": "💳 Tarjeta al recibir (llevar datáfono)",
                 "qr_entrega": "📱 QR / Bre-B al recibir", "transferencia": "🏦 Transferencia",
                 "link": "💳 Link de pago"}
NOMBRE_ESTADO = {"CONTRA_ENTREGA": "Se cobra al entregar", "PENDIENTE": "⏳ Esperando pago", "APROBADO": "✅ Pagado",
                 "REVISAR": "⚠️ Revisar el pago", "RECHAZADO": "❌ Pago rechazado", "EXPIRADO": "Link vencido"}
NOMBRE_ENTREGA = {"EN_CAMINO": "🛵 En camino", "ENTREGADO": "✅ Entregado", "CANCELADO": "🚫 Cancelado"}
NOMBRE_FUDO = {"PENDIENTE": "⏳ Enviando a Fudo…", "ENVIANDO": "⏳ Enviando a Fudo…", "ENVIADO": "✅ En Fudo",
               "MANUAL": "✅ En Fudo (a mano)", "ERROR": "⚠️ No llegó a Fudo", "DUDOSO": "❓ Revisa si está en Fudo"}
CODIGO_FUDO = re.compile(r"[0-9]{1,10}")  # los ids de producto de Fudo son solo números
HORA = re.compile(r"([01]\d|2[0-3]):[0-5]\d")
MAX_CATEGORIA = whatsapp.MAX_TITULO  # para que el nombre se vea completo en la lista para tocar
MAX_ADICIONES = 12                   # por producto (con más de 9, la lista de WhatsApp va por páginas)
MAX_SABORES = 10                     # por producto: caben todos en una lista de WhatsApp (máximo 10 filas)
MAX_BOLAS = 9                        # bolas de helado (sabores a elegir) por producto
MAX_DESCRIPCION = 150                # el texto bajo el nombre del producto en el menú
MAX_INGREDIENTES = 15                # por producto, para saber qué sale distinto si se acaba uno
MAX_TARIFAS_KM = 6                   # filas de precios por distancia en el panel
MAX_SUGERENCIAS = 3                  # productos que el bot puede ofrecer antes de cerrar (ofrece uno solo)
ADICION = re.compile(r"(.+?)(?:\s*\+?\s*\$?\s*([0-9][0-9.]*))?")  # "Tocineta 3.000" o "Sin cebolla"
CODIGO_CUPON = re.compile(r"[A-Z0-9-]{4,20}")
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
    if request.blueprint in ("sitio", "carta"):  # páginas públicas: sin sesión ni cookie (y funcionan sin PANEL_SECRET_KEY)
        return {}
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return {"csrf": session["csrf"], "plata": plata, "hora_local": textos.hora_local}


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
def _estado_zonas(negocio_id, negocio):
    """Para la tarjeta de zonas de la pantalla de pedidos: cada zona con si está abierta, y el límite de km."""
    ahora, cierres = horario.ahora_en(negocio), db.cierres_vigentes(negocio_id)
    filas = []
    for num, z in negocio["zonas"].items():
        abierta, motivo = zonas_entrega.disponible(negocio_id, negocio, num, ahora, cierres=cierres)
        filas.append({"num": num, "nombre": z["nombre"], "abierta": abierta, "motivo": motivo,
                      "cerrada_a_mano": f"zona:{num}" in cierres})
    return {"zonas": filas, "limite": cierres.get("limite_km"), "gps": usa_gps(negocio),
            "muchas": zonas_entrega.muchas(negocio),
            "orden": [{"num": num, "nombre": z["nombre"]} for num, z in zonas_entrega.ordenadas(negocio)]}


def _datos_pedidos(negocio_id, negocio):
    pedidos = db.pedidos_por_atender(negocio_id, 50)
    return dict(negocio=negocio, pedidos=pedidos, fudo_activo=fudo.activo(negocio), nombre_fudo=NOMBRE_FUDO,
                estado_zonas=_estado_zonas(negocio_id, negocio),
                envios_fudo=db.envios_fudo_de(negocio_id, [p["id"] for p in pedidos]),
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


@bp.post("/pedidos/<int:pedido_id>/fudo/<accion>")
@requiere_entrar
def accion_fudo(negocio_id, negocio, pedido_id, accion):
    """enviar: un pedido pagado que no se mandó solo (p. ej. un pago tardío ya confirmado con el cliente).
    reenviar / manual: el dueño decide sobre un envío que falló o quedó dudoso."""
    pedido = db.obtener_pedido(negocio_id, pedido_id)  # siempre del propio restaurante
    if pedido is None or accion not in ("enviar", "reenviar", "manual"):
        abort(404)
    if not fudo.activo(negocio):
        return _responder("Fudo no está activo para este restaurante (revisa Negocio > Fudo).")
    if accion == "enviar":
        if pedido["estado_pago"] not in db.VENDIDO or pedido["entrega"] == "CANCELADO":
            return _responder(f"El pedido #{pedido_id} no está pagado: no se manda a Fudo.")
        if not fudo.programar_envio(negocio_id, pedido_id) or db.envio_fudo(negocio_id, pedido_id) is None:
            return _responder("No se pudo mandar a Fudo.")
        return _responder(f"📤 Pedido #{pedido_id} enviado a Fudo.")
    if not db.decidir_envio_fudo(negocio_id, pedido_id, accion):
        return _responder(f"El pedido #{pedido_id} no tiene un envío a Fudo con problema.")
    if accion == "reenviar":  # ya quedó PENDIENTE en la bandeja: se manda ya mismo, en segundo plano
        cola.encolar(f"fudo:{negocio_id}", fudo.procesar_pendientes, negocio_id)
        return _responder(f"📤 Reenviando el pedido #{pedido_id} a Fudo.")
    return _responder(f"✅ Anotado: el pedido #{pedido_id} ya está en Fudo.")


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


def _leer_adiciones(texto):
    """"Tocineta 3000, Queso extra 2.500, Sin cebolla" -> [{"nombre", "precio"}], o None si algo está mal.
    Sin precio = gratis (sirve para opciones como "Sin cebolla" o "Término medio")."""
    adiciones = []
    for parte in (texto or "").split(","):
        parte = " ".join(parte.split())
        if not parte:
            continue
        m = ADICION.fullmatch(parte)
        nombre = m.group(1).strip() if m else ""
        precio = _entero(m.group(2), 0, 1_000_000) if m and m.group(2) else 0
        if not 1 <= len(nombre) <= 30 or precio is None or flujo.ENLACE.search(nombre):
            return None
        adiciones.append({"nombre": nombre, "precio": precio})
    return adiciones if len(adiciones) <= MAX_ADICIONES else None


def _leer_ingredientes(texto):
    """"Carne desmechada, papa, queso" -> ["carne desmechada", "papa", "queso"], o None si algo está mal."""
    lista = []
    for parte in (texto or "").split(","):
        parte = " ".join(parte.split())
        if not parte:
            continue
        if not 2 <= len(parte) <= ingredientes.MAX_INGREDIENTE or flujo.ENLACE.search(parte):
            return None
        if parte.lower() not in (i.lower() for i in lista):
            lista.append(parte)
    return lista if len(lista) <= MAX_INGREDIENTES else None


def _leer_sabores(texto):
    """"Chocolate, Vainilla, Ron pasas" -> ["Chocolate", "Vainilla", "Ron pasas"], o None si algo está mal."""
    lista = []
    for parte in (texto or "").split(","):
        parte = " ".join(parte.split())
        if not parte:
            continue
        if len(parte) > 24 or flujo.ENLACE.search(parte):  # 24: lo que cabe en el título de una lista de WhatsApp
            return None
        if parte.lower() not in (x.lower() for x in lista):
            lista.append(parte)
    return lista if len(lista) <= MAX_SABORES else None


def _leer_producto(form, sufijo):
    """Un producto del formulario del menú, o None si algo está mal. La categoría y las adiciones son opcionales."""
    nombre = _texto(form.get(f"nombre_{sufijo}"), 60)
    precio = _entero(form.get(f"precio_{sufijo}"), 0, 10_000_000)
    categoria = " ".join((form.get(f"categoria_{sufijo}") or "").split())
    adiciones = _leer_adiciones(form.get(f"adiciones_{sufijo}"))
    codigo_fudo = (form.get(f"fudo_{sufijo}") or "").strip()
    lleva = _leer_ingredientes(form.get(f"ingredientes_{sufijo}"))
    incluidas = _entero(form.get(f"incluidas_{sufijo}") or "0", 0, MAX_ADICIONES)
    bolas = _entero(form.get(f"bolas_{sufijo}") or "0", 0, MAX_BOLAS)
    sabores = _leer_sabores(form.get(f"sabores_{sufijo}"))
    descripcion = " ".join((form.get(f"descripcion_{sufijo}") or "").split())
    if bolas is None or sabores is None or len(descripcion) > MAX_DESCRIPCION or flujo.ENLACE.search(descripcion):
        return None
    if nombre is None or precio is None or len(categoria) > MAX_CATEGORIA or adiciones is None:
        return None
    if lleva is None or incluidas is None:
        return None
    if codigo_fudo and not CODIGO_FUDO.fullmatch(codigo_fudo):
        return None
    producto = {"nombre": nombre, "precio": precio}
    if categoria:
        producto["categoria"] = categoria
    if adiciones:
        producto["adiciones"] = adiciones
    if codigo_fudo:
        producto["fudo_id"] = codigo_fudo
    if lleva:
        producto["ingredientes"] = lleva
    if incluidas and adiciones:
        producto["incluidas"] = incluidas
    if descripcion:
        producto["descripcion"] = descripcion
    if bolas and sabores:  # sin sabores no hay qué elegir: las bolas no se guardan
        producto["bolas"] = bolas
        producto["sabores"] = sabores
    try:
        negocios.validar_menu({0: producto})  # mismas reglas de precio que al cargar el menú
    except ValueError:
        return None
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
                errores.append(f"Producto {num}: revisa el nombre, el precio, la categoría (máximo {MAX_CATEGORIA} letras) "
                               f"las adiciones (máximo {MAX_ADICIONES}, ej: Tocineta 3000, Sin cebolla), "
                               f"las incluidas (0 a {MAX_ADICIONES}), los ingredientes (máximo {MAX_INGREDIENTES}, "
                               "separados por coma), la descripción (máximo {MAX_DESCRIPCION} letras, sin enlaces), las bolas (0 a {MAX_BOLAS}), "
                               f"los sabores (máximo {MAX_SABORES}, de hasta 24 letras, separados por coma) y el código de Fudo (solo números).")
                continue
            if nuevo["menu"][num].get("mitades"):  # no está en el formulario: se conserva tal cual
                producto["mitades"] = True
            nuevo["menu"][num] = producto
            agotados[num] = bool(request.form.get(f"agotado_{num}"))
        if request.form.get("nombre_nuevo"):
            producto = _leer_producto(request.form, "nuevo")
            if producto is None:
                errores.append(f"Producto nuevo: revisa el nombre, el precio, la categoría (máximo {MAX_CATEGORIA} letras) "
                               f"y las adiciones (máximo {MAX_ADICIONES}).")
            else:
                nuevo["menu"][max(nuevo["menu"], default=0) + 1] = producto
        if not nuevo["menu"]:
            errores.append("El menú no puede quedar vacío.")
        sugerencias = []
        for i in range(1, MAX_SUGERENCIAS + 1):  # en orden de preferencia, sin repetidos
            num = _entero(request.form.get(f"sugerencia_{i}"), 0, 10_000)
            if num in nuevo["menu"] and num not in sugerencias:
                sugerencias.append(num)
        nuevo["sugerencias"] = sugerencias
        nuevo.pop("sugerencia", None)  # formato viejo (una sola)
        if errores:
            for e in errores:
                flash(e)
        else:
            try:
                negocios.guardar(negocio_id, nuevo)
            except ValueError as e:
                flash(f"No se guardó el menú. {e}")
                return redirect(url_for("panel.menu"))
            for num, agotado in agotados.items():
                db.marcar_agotado(negocio_id, num, agotado)
            flash("✅ Menú guardado. Los clientes ya lo ven así.")
        return redirect(url_for("panel.menu"))
    elegidas = flujo.sugerencias_del_negocio(negocio)
    return render_template("panel/menu.html", negocio=negocio, agotados=db.agotados(negocio_id),
                           sugerencias=elegidas + [0] * (MAX_SUGERENCIAS - len(elegidas)))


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
            try:
                negocios.guardar(negocio_id, nuevo)
            except ValueError as e:
                flash(f"No se guardaron los datos. {e}")
                return redirect(url_for("panel.datos_negocio"))
            if nuevo["dueno_telefono"] != negocio.get("dueno_telefono"):
                db.bloquear_dueno(negocio_id)  # el número nuevo también tiene que poner el PIN
            flash("✅ Datos guardados.")
        return redirect(url_for("panel.datos_negocio"))
    return render_template("panel/negocio.html", negocio=negocio, dias=config.DIAS, config_tiempo=config.TIEMPO_ENTREGA,
                           fudo_llaves=fudo.llaves_puestas(negocio), prefijo=negocio.get("prefijo_env", ""))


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
    sticker = (form.get("sticker") or "").strip()
    if sticker and not whatsapp.STICKER.fullmatch(sticker):
        errores.append("El sticker debe ser un link https que termine en .webp, o el número (id) que da Meta.")
    nuevo["sticker"] = sticker or None

    # Recoger en el local
    direccion_local = _texto(form.get("recoger_direccion"), 120)
    recoger = {"activo": bool(form.get("recoger_activo")), "direccion": direccion_local,
               "tiempo": _texto(form.get("recoger_tiempo"), 30)}
    if direccion_local and flujo.ENLACE.search(direccion_local):
        errores.append("La dirección del local no puede tener enlaces.")
    if recoger["activo"] and not direccion_local:
        errores.append("Para ofrecer 'recoger en el local' escribe la dirección del local.")
    nuevo["recoger"] = recoger

    nuevo["carta_web"] = bool(form.get("carta_web"))

    # Fudo (las llaves NO van aquí: se ponen en el servidor)
    domicilio_fudo = (form.get("fudo_domicilio") or "").strip()
    if domicilio_fudo and not CODIGO_FUDO.fullmatch(domicilio_fudo):
        errores.append("El código de Fudo del domicilio debe tener solo números.")
    nuevo["fudo"] = {"activo": bool(form.get("fudo_activo")), "enviar_efectivo": bool(form.get("fudo_efectivo")),
                     "producto_domicilio": domicilio_fudo or None}

    # Pagos
    nuevo["pagos"]["efectivo"] = bool(form.get("efectivo"))
    nuevo["pagos"]["tarjeta_entrega"] = bool(form.get("tarjeta_entrega"))
    nuevo["pagos"]["qr_entrega"] = bool(form.get("qr_entrega"))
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
            errores.append(f"Zona {zona['nombre']}: revisa nombre, costo, mínimo y el horario de entrega (HH:MM).")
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

    # Domicilio por distancia: la ubicación del local y los precios por km
    ubicacion = (form.get("ubicacion_local") or "").strip()
    coordenadas = leer_ubicacion(ubicacion.replace(" ", "")) if ubicacion else None
    if ubicacion and coordenadas is None:
        errores.append("La ubicación del local debe ser 'latitud, longitud' (cópiala de Google Maps: clic derecho "
                       "sobre el local). Ej: 4.6533, -74.0836")
    nuevo["ubicacion_local"] = f"{coordenadas[0]:.6f},{coordenadas[1]:.6f}" if coordenadas else None
    tarifas, vistos = [], set()
    for i in range(1, MAX_TARIFAS_KM + 1):
        hasta_km = (form.get(f"tarifa_km_{i}") or "").strip().replace(",", ".")
        if not hasta_km and not form.get(f"tarifa_costo_{i}"):
            continue  # fila vacía
        tarifa = _leer_tarifa(form, i, hasta_km)
        if tarifa is None or tarifa["hasta"] in vistos:
            errores.append(f"Precio por km {i}: revisa los km (0,5 a 50, sin repetir), el costo, el mínimo "
                           "y el horario (HH:MM).")
            continue
        vistos.add(tarifa["hasta"])
        tarifas.append(tarifa)
    if tarifas and not coordenadas:
        errores.append("Para cobrar por distancia, escribe primero la ubicación del local.")
    nuevo["tarifas_km"] = sorted(tarifas, key=lambda t: t["hasta"])
    if not any(nuevo["pagos"].get(m) for m in (*config.AL_RECIBIR, "transferencia")) and \
            not all(nuevo["pagos"].get("link", {}).get(k) for k in negocios.LLAVES_WOMPI):
        errores.append("Debe quedar al menos una forma de pago activa.")
    return nuevo, errores


def _leer_horario_entrega(desde, hasta):
    """("11:00", "21:00"), None si los dos están vacíos (entrega a toda hora), o False si algo está mal."""
    desde, hasta = (desde or "").strip(), (hasta or "").strip()
    if not desde and not hasta:
        return None
    if HORA.fullmatch(desde) and HORA.fullmatch(hasta):
        return (desde, hasta)
    return False


def _leer_zona(form, patron):
    nombre = _texto(form.get(patron.format("nombre")), 40)
    costo = _entero(form.get(patron.format("costo")), 0, 1_000_000)
    minimo = _entero(form.get(patron.format("minimo")), 0, 10_000_000)
    rango = _leer_horario_entrega(form.get(patron.format("desde")), form.get(patron.format("hasta")))
    nota = " ".join((form.get(patron.format("nota")) or "").split())
    if nombre is None or costo is None or minimo is None or rango is False or flujo.ENLACE.search(nombre):
        return None
    if len(nota) > 80 or flujo.ENLACE.search(nota):  # la nota la lee el cliente: sin enlaces
        return None
    zona = {"nombre": nombre, "costo": costo, "minimo": minimo}
    if rango:
        zona["horario"] = rango
    if nota:
        zona["nota"] = nota
    return zona


def _leer_tarifa(form, i, hasta_km):
    """Una fila de precios por km, o None si algo está mal."""
    try:
        km = round(float(hasta_km), 1)
    except ValueError:
        return None
    costo = _entero(form.get(f"tarifa_costo_{i}"), 0, 1_000_000)
    minimo = _entero(form.get(f"tarifa_minimo_{i}") or "0", 0, 10_000_000)
    rango = _leer_horario_entrega(form.get(f"tarifa_desde_{i}"), form.get(f"tarifa_hasta_{i}"))
    if not 0.5 <= km <= 50 or costo is None or minimo is None or rango is False:
        return None
    tarifa = {"hasta": km, "costo": costo, "minimo": minimo}
    if rango:
        tarifa["horario"] = rango
    return tarifa


# ---------------------------------------------------------------- cerrar y abrir zonas (desde la pantalla de pedidos)
@bp.post("/zonas/cerrar")
@requiere_entrar
def cerrar_zona_elegida(negocio_id, negocio):
    """Con muchos barrios, la pantalla de pedidos tiene una lista desplegable en vez de un botón por barrio."""
    num = request.form.get("num", "")
    if not num.isdigit():
        abort(400)
    return cerrar_zona.__wrapped__(negocio_id, negocio, int(num))


@bp.post("/zonas/cerrar/<int:num>")
@requiere_entrar
def cerrar_zona(negocio_id, negocio, num):
    """Botones de la pantalla de pedidos: cerrar una zona sin hora de fin, o por una hora. Usa EXACTAMENTE la misma
    lógica que los comandos por WhatsApp; el texto del comando se arma solo con números que ya se revisaron."""
    if num not in negocio["zonas"]:
        abort(404)
    duracion = request.form.get("duracion", "")
    if duracion not in ("", "1h"):
        abort(400)
    fin = ""
    if duracion == "1h":
        fin = f" hasta {(horario.ahora_en(negocio) + timedelta(hours=1)).strftime('%H:%M')}"
    return _responder(dueno.manejar(negocio_id, negocio, f"cerrar zona {num}{fin}")[0].replace("*", ""))


@bp.post("/zonas/abrir/<que>")
@requiere_entrar
def abrir_zona(negocio_id, negocio, que):
    if que.isdigit() and int(que) in negocio["zonas"]:
        comando = f"abrir zona {int(que)}"
    elif que == "limite":
        comando = "quitar limite"
    else:
        abort(404)
    return _responder(dueno.manejar(negocio_id, negocio, comando)[0].replace("*", ""))


# ---------------------------------------------------------------- clientes fieles (sellos, cupones, reseñas)
@bp.route("/clientes", methods=["GET", "POST"])
@requiere_entrar
def clientes(negocio_id, negocio):
    if request.method == "POST":
        accion = request.form.get("accion")
        if accion == "ajustes":
            _guardar_ajustes_clientes(negocio_id, negocio, request.form)
        elif accion == "crear_cupon":
            _crear_cupon(negocio_id, request.form)
        elif accion == "desactivar_cupon":
            codigo = (request.form.get("codigo") or "").upper()
            flash("🛑 Cupón desactivado." if db.desactivar_cupon(negocio_id, codigo) else "Ese cupón ya no estaba activo.")
        return redirect(url_for("panel.clientes"))
    opiniones = db.calificaciones_desde(negocio_id, db.hace_utc(days=30))
    promedio = sum(c["estrellas"] for c in opiniones) / len(opiniones) if opiniones else None
    return render_template("panel/clientes.html", negocio=negocio, cupones=db.cupones(negocio_id),
                           opiniones=opiniones[:20], promedio=promedio, ahora=db.ahora_utc())


def _guardar_ajustes_clientes(negocio_id, negocio, form):
    nuevo = copy.deepcopy(negocio)
    meta = _entero(form.get("sellos_meta"), 0, 20)
    resenas = (form.get("enlace_resenas") or "").strip()
    errores = []
    if meta is None:
        errores.append("Los sellos para el premio van de 0 (apagado) a 20.")
    if resenas and not re.fullmatch(r"https://[^\s<>\"]{4,300}", resenas):
        errores.append("El link de reseñas debe empezar por https:// (cópialo de tu perfil de Google).")
    if errores:
        for e in errores:
            flash(e)
        return
    nuevo["sellos_meta"] = meta
    nuevo["enlace_resenas"] = resenas or None
    nuevo["reporte_semanal"] = bool(form.get("reporte_semanal"))
    try:
        negocios.guardar(negocio_id, nuevo)
    except ValueError as e:
        flash(f"No se guardaron los ajustes. {e}")
        return
    flash("✅ Ajustes guardados.")


def _crear_cupon(negocio_id, form):
    """Valida todo antes de crear. Si el código se deja vacío, se inventa uno al azar (difícil de adivinar)."""
    codigo = (form.get("codigo") or "").strip().upper() or secrets.token_hex(4).upper()
    tipo = form.get("tipo")
    valor = _entero(form.get("valor"), 1, 50 if tipo == "porcentaje" else 1_000_000)
    usos = _entero(form.get("usos_max"), 1, 10_000)
    dias = _entero(form.get("dias"), 0, 365)
    errores = []
    if not CODIGO_CUPON.fullmatch(codigo):
        errores.append("El código debe tener de 4 a 20 letras o números, sin espacios (ej: AMIGO10).")
    if tipo not in ("porcentaje", "valor"):
        errores.append("Elige si el cupón es un porcentaje o un valor en pesos.")
    if valor is None:
        errores.append("El descuento debe ser de 1 a 50 % (o un valor en pesos).")
    if usos is None:
        errores.append("¿Cuántas personas lo pueden usar? Escribe un número de 1 a 10.000.")
    if dias is None:
        errores.append("Los días de validez van de 0 (no vence) a 365.")
    if errores:
        for e in errores:
            flash(e)
        return
    vence = db.hace_utc(days=-dias) if dias else None
    if db.crear_cupon(negocio_id, codigo, tipo, valor, usos, vence):
        flash(f"🎟️ Cupón {codigo} creado. Tus clientes lo usan escribiendo: cupon {codigo}")
    else:
        flash(f"Ya existe un cupón {codigo}. Usa otro código.")
