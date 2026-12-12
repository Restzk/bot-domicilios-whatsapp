"""
SERVIDOR (Flask): las puertas por las que entran los avisos de Meta y de Wompi.
Local:       python app.py
Producción:  gunicorn app:app   (ver README)
"""
import hashlib
import hmac
import logging
import os
import time

from flask import Flask, request
from werkzeug.middleware.proxy_fix import ProxyFix

from bot import antispam, carta, cola, config, db, dueno, flujo, negocios, pagos, panel, sitio, tareas, textos, whatsapp

log = logging.getLogger("domicilios")
MAX_ANTIGUEDAD = 2 * 24 * 3600  # segundos: lo mismo que se recuerdan los ids de mensaje


def firma_meta_valida(cuerpo, header, secreto):
    """Meta firma cada aviso con HMAC-SHA256 del cuerpo usando el App Secret de tu app
    y lo manda en X-Hub-Signature-256 ("sha256=..."). Sin esto, cualquiera que conozca la URL
    podría inventar mensajes: pedidos falsos o hacer que el bot escriba (y cobre) a cualquier número."""
    if not secreto or not header or not header.startswith("sha256="):
        return False
    esperado = hmac.new(secreto.encode(), cuerpo, hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperado, header[len("sha256="):])


def mensaje_viejo(msg, ahora=None):
    """Los ids de mensaje se guardan 2 días (db.mensaje_nuevo). Un aviso más viejo que eso podría ser uno
    capturado y reenviado (replay): se ignora en vez de responderlo como si fuera nuevo."""
    try:
        enviado = int(msg.get("timestamp") or 0)
    except (TypeError, ValueError):
        return True
    return bool(enviado) and (ahora or time.time()) - enviado > MAX_ANTIGUEDAD


def procesar_mensaje(phone_id, negocio_id, msg):
    negocio = config.NEGOCIOS[negocio_id]
    telefono, tipo = msg["from"], msg["type"]
    if mensaje_viejo(msg):
        log.warning("Mensaje de hace más de 2 días de %s: se ignora", whatsapp.telefono_oculto(telefono))
        return
    if not db.mensaje_nuevo(msg["id"], telefono):
        return  # Meta reenvió un mensaje que ya respondimos
    soy_dueno = dueno.es_dueno(negocio, telefono)
    if not soy_dueno and antispam.es_spam(telefono):
        log.warning("Demasiados mensajes de %s: se ignoran por ahora", whatsapp.telefono_oculto(telefono))
        return
    if soy_dueno and tipo == "text":
        # Que el mensaje venga del número del dueño no prueba que lo escriba el dueño (celular perdido o cuenta
        # robada): los comandos piden además su PIN, y quedan activos solo unas horas
        respuesta = dueno.desbloquear(negocio_id, msg["text"]["body"])
        if respuesta:
            whatsapp.enviar(phone_id, telefono, respuesta)
            return
        if dueno.es_comando(msg["text"]["body"]) and not db.dueno_desbloqueado(negocio_id):
            whatsapp.enviar(phone_id, telefono, dueno.mensaje_bloqueado(negocio_id))  # sin ejecutar nada
            return
        resultado = dueno.manejar(negocio_id, negocio, msg["text"]["body"])
        if resultado:
            respuesta, avisos = resultado
            dueno.enviar_avisos(negocio, avisos)
            whatsapp.enviar(phone_id, telefono, respuesta)
            return
    if tipo == "text":
        respuesta = flujo.handle_message(negocio_id, telefono, msg["text"]["body"])
    elif tipo == "interactive":  # tocó una opción de una lista: llega el id que le pusimos a esa opción
        opcion = msg.get("interactive", {}).get("list_reply") or {}
        respuesta = flujo.handle_message(negocio_id, telefono, opcion.get("id"))
    elif tipo == "image":
        respuesta = flujo.recibir_comprobante(negocio_id, telefono, msg["image"]["id"])
    elif tipo == "location":
        lugar = msg["location"]
        direccion = " ".join(x for x in (lugar.get("name"), lugar.get("address")) if x)
        respuesta = flujo.recibir_ubicacion(negocio_id, telefono, lugar.get("latitude"),
                                            lugar.get("longitude"), direccion)
    elif tipo in ("reaction", "unsupported", "system"):
        return  # un 👍 a un mensaje no necesita respuesta
    else:
        respuesta = "Por ahora solo entiendo mensajes de texto 🙏 Escribe *hola* para ver el menú."
    whatsapp.enviar(phone_id, telefono, respuesta)


def crear_app():
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024  # 1 MB: los avisos de Meta y Wompi pesan unos pocos KB
    # En Render, Railway, etc. las visitas llegan a través de un proxy: sin esto, todas parecerían venir de la
    # misma IP (la del proxy). Solo se confía en tantos proxies como diga PROXIES_CONFIABLES (0 en tu PC):
    # si se confiara de más, un atacante podría inventarse la IP con la cabecera X-Forwarded-For.
    proxies = int(os.environ.get("PROXIES_CONFIABLES", "0"))
    if proxies:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=proxies, x_proto=proxies)
    VERIFY = os.environ.get("VERIFY_TOKEN")
    APP_SECRET = os.environ.get("META_APP_SECRET")
    if config.secreto_debil(VERIFY):
        log.error("VERIFY_TOKEN falta o es débil (mínimo %s caracteres aleatorios): Meta no podrá verificar el webhook.",
                  config.MIN_SECRETO)
        VERIFY = None
    if not APP_SECRET:
        log.warning("Falta META_APP_SECRET: el webhook de WhatsApp rechazará todo.")

    @app.get("/salud")  # para que el hosting o un monitor compruebe que el bot está vivo
    def salud():
        # Si la copia de seguridad diaria lleva días sin hacerse, el monitor (UptimeRobot) te avisa
        if tareas.respaldo_atrasado():
            return "respaldo atrasado: revisa los logs del servidor", 503
        return "ok", 200

    @app.get("/webhook")  # Meta llama aquí una vez para verificar tu servidor
    def verificar():
        token = request.args.get("hub.verify_token", "")
        if (VERIFY and request.args.get("hub.mode") == "subscribe"
                and hmac.compare_digest(token.encode(), VERIFY.encode())):
            # Texto plano: el challenge se devuelve tal cual y nunca debe interpretarse como página web
            return request.args.get("hub.challenge", ""), 200, {"Content-Type": "text/plain; charset=utf-8"}
        return "token inválido", 403

    @app.post("/webhook")  # Meta llama aquí cada vez que un cliente escribe
    def recibir():
        if not firma_meta_valida(request.get_data(), request.headers.get("X-Hub-Signature-256"), APP_SECRET):
            return "firma inválida", 401
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return "ok", 200
        negocios.refrescar()  # por si el dueño cambió menú, zonas u horario desde el panel
        # Meta puede agrupar varios mensajes en un solo aviso: se recorren todos
        for entry in data.get("entry") or []:
            for change in entry.get("changes") or []:
                value = change.get("value") or {}
                phone_id = (value.get("metadata") or {}).get("phone_number_id")
                negocio_id = whatsapp.negocio_por_phone_id(phone_id)
                if negocio_id is None:
                    continue  # número que no es de ningún negocio registrado
                for msg in value.get("messages") or []:  # sin "messages": confirmaciones de lectura, etc.
                    # Se procesa en segundo plano y se responde 200 ya: si tardamos, Meta reenvía el aviso.
                    # Los errores quedan en el log (la cola los atrapa) y nunca devuelven 500 a Meta.
                    cola.encolar(msg.get("from"), procesar_mensaje, phone_id, negocio_id, msg)
        return "ok", 200

    @app.post("/webhook-pagos/<negocio_id>")  # Wompi llama aquí cada vez que cambia un pago
    def webhook_pagos(negocio_id):
        evento = request.get_json(silent=True)
        if not isinstance(evento, dict):
            return "", 400
        negocios.refrescar()
        codigo, resultado = pagos.procesar_evento_pago(negocio_id, evento, request.headers.get("X-Event-Checksum"))
        if resultado:  # avisarle al cliente por WhatsApp (en segundo plano)
            telefono = resultado["pedido"]["telefono"]
            negocio = config.NEGOCIOS[negocio_id]
            cola.encolar(telefono, whatsapp.enviar, negocio["phone_id"], telefono,
                         textos.texto_resultado_pago(negocio, resultado))
        return "", codigo  # Wompi reintenta si no recibe 200

    panel.registrar(app)
    carta.registrar(app)  # la carta web (/carta/<link>): el cliente arma su pedido en una página
    sitio.registrar(app)  # página del restaurante (/) y política de privacidad (/privacidad), si hay sitio.json
    if os.environ.get("DEMO") == "1":  # solo con: python demo.py (nunca en el servidor real)
        from bot import demo
        demo.registrar(app)
    if tareas.bajo_gunicorn():
        # gunicorn puede importar la app en el maestro antes del fork: el worker arranca las tareas
        # (gunicorn.conf.py). Esta visita es solo el respaldo por si ese archivo no se cargara.
        app.before_request(tareas.iniciar)
    else:
        tareas.iniciar()  # respaldo diario y vencimiento de links, en segundo plano
    return app


app = crear_app()

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    app.run(port=5000)  # sin debug=True: el modo debug permite ejecutar código desde el navegador
