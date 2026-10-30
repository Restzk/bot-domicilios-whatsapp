"""
PAGOS: qué métodos ofrece cada negocio, el link de Wompi y el aviso de pago (webhook).
Aquí no se arma ningún mensaje para el cliente: eso está en textos.py.
"""
import hashlib
import hmac
import logging
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from . import config, db, notificaciones

log = logging.getLogger("domicilios")
CADA_CUANTO_EXPIRAR = 60  # segundos: revisar links vencidos en cada mensaje sería escribir en la base sin necesidad
_ultima_expiracion = 0.0


# ---------------------------------------------------------------- métodos
def link_configurado(negocio):
    cfg = negocio["pagos"].get("link")
    return bool(cfg and cfg.get("public_key") and cfg.get("integrity_secret") and cfg.get("events_secret"))


def minutos_expira(negocio):
    """Cuánto dura un link de pago. Se usa para el link de Wompi, para vencerlo en la base y en el mensaje."""
    return (negocio["pagos"].get("link") or {}).get("minutos_expira", 30)


def metodos_pago(negocio):
    """Métodos activos, en orden fijo: ['efectivo', 'transferencia', 'link']"""
    activos = [m for m in ("efectivo", "transferencia") if negocio["pagos"].get(m)]
    return activos + (["link"] if link_configurado(negocio) else [])


# ---------------------------------------------------------------- link de Wompi
def generar_link_pago(negocio, valor, referencia, ahora=None):
    """Crea el link de Wompi con el valor exacto, la referencia del pedido y una fecha de vencimiento.
    La firma de integridad impide que alguien cambie el valor o el vencimiento en la URL:
    sha256(referencia + valor_en_centavos + moneda + fecha_expiracion + secreto_de_integridad).
    Con expiration-time es Wompi quien bloquea el pago cuando el link vence (no solo nuestra base)."""
    cfg = negocio["pagos"]["link"]
    centavos = valor * 100
    ahora = ahora or datetime.now(timezone.utc)
    expira = (ahora + timedelta(minutes=minutos_expira(negocio))).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    firma = hashlib.sha256(f"{referencia}{centavos}COP{expira}{cfg['integrity_secret']}".encode()).hexdigest()
    params = {
        "public-key": cfg["public_key"],
        "currency": "COP",
        "amount-in-cents": centavos,
        "reference": referencia,
        "expiration-time": expira,
        "signature:integrity": firma,
    }
    return config.CHECKOUT_WOMPI + "?" + urlencode(params)


def expirar_pedidos_vencidos():
    """Marca como EXPIRADO los links que llevan demasiado tiempo sin pagarse.
    Se llama en cada aviso de pago y, como mucho una vez por minuto, al llegar mensajes
    (expirar_si_toca). En producción conviene además una tarea programada."""
    global _ultima_expiracion
    _ultima_expiracion = time.monotonic()
    for nid, n in config.NEGOCIOS.items():
        if n["pagos"].get("link"):
            db.expirar_links(nid, minutos_expira(n))


def expirar_si_toca():
    """Versión para cada mensaje: solo revisa si pasó al menos CADA_CUANTO_EXPIRAR desde la última vez."""
    if time.monotonic() - _ultima_expiracion >= CADA_CUANTO_EXPIRAR:
        expirar_pedidos_vencidos()


def armar_evento(referencia, estado, monto_centavos, secreto, tx_id, timestamp):
    """Un aviso firmado exactamente como lo firma Wompi. Lo usan el simulador (para hacer de Wompi)
    y las pruebas; el servidor de verdad nunca lo necesita."""
    firma = hashlib.sha256(f"{tx_id}{estado}{monto_centavos}{timestamp}{secreto}".encode()).hexdigest()
    return {
        "event": "transaction.updated",
        "data": {"transaction": {"id": tx_id, "reference": referencia, "status": estado,
                                 "amount_in_cents": monto_centavos, "currency": "COP"}},
        "timestamp": timestamp,
        "signature": {"properties": ["transaction.id", "transaction.status", "transaction.amount_in_cents"],
                      "checksum": firma},
    }


# ---------------------------------------------------------------- aviso de pago (webhook)
def verificar_firma(negocio, evento, checksum_header=None):
    """Comprueba que el aviso lo mandó Wompi y no un tercero.
    Wompi calcula sha256 de: los valores que indica signature.properties (en ese orden)
    + el timestamp del evento + tu secreto de eventos, y lo manda en signature.checksum
    (y en el header X-Event-Checksum). Nosotros repetimos la cuenta y comparamos."""
    secreto = (negocio["pagos"].get("link") or {}).get("events_secret")
    if not secreto:
        return False
    firma = evento.get("signature") or {}
    valores = []
    for ruta in firma.get("properties", []):  # "transaction.id" -> evento["data"]["transaction"]["id"]
        valor = evento["data"]
        for parte in ruta.split("."):
            valor = valor[parte]
        valores.append(str(valor))
    cadena = "".join(valores) + str(evento["timestamp"]) + secreto
    esperado = hashlib.sha256(cadena.encode()).hexdigest()
    recibido = (firma.get("checksum") or checksum_header or "").lower()
    return hmac.compare_digest(esperado, recibido)  # comparación segura contra ataques de tiempo


def procesar_evento_pago(negocio_id, evento, checksum_header=None):
    """Procesa un aviso de Wompi. Devuelve (código_http, resultado).
    resultado es None, o un dict {"pedido": fila, "estado": ..., "tardio": bool}
    cuando hay que avisarle algo al cliente."""
    negocio = config.NEGOCIOS.get(negocio_id)
    if not negocio or not link_configurado(negocio):
        return 404, None
    try:
        if not verificar_firma(negocio, evento, checksum_header):
            return 401, None  # firma inválida: se ignora, no es de Wompi
        if evento.get("event") != "transaction.updated":
            return 200, None  # otro tipo de evento, no nos interesa
        tx = evento["data"]["transaction"]
        referencia, estado_wompi, monto = tx["reference"], tx["status"], tx["amount_in_cents"]
        moneda = tx.get("currency", "COP")
    except (KeyError, TypeError, AttributeError):
        return 400, None

    expirar_pedidos_vencidos()
    resultado = _aplicar_pago(negocio_id, referencia, estado_wompi, monto, moneda, tx.get("id"))
    # Los avisos van DESPUÉS de cerrar la transacción: mandar un WhatsApp tarda segundos y no debe
    # dejar la base bloqueada para los demás clientes, ni deshacer el pago si el aviso falla.
    # Si el aviso falla se registra y se responde 200 igual: un reintento de Wompi ya no avisaría
    # (el pago quedó guardado), así que el error debe quedar a la vista en los logs.
    try:
        if resultado and resultado["estado"] == "REVISAR":
            notificaciones.alerta_monto(negocio, resultado["pedido"], monto)
        elif resultado and resultado["estado"] == "APROBADO":
            notificaciones.pedido_pagado(negocio, resultado["pedido"], resultado["tardio"])
    except Exception:
        log.exception("No se pudo avisar al negocio del pago del pedido %s", resultado["pedido"]["id"])
    return 200, resultado


def _aplicar_pago(negocio_id, referencia, estado_wompi, monto, moneda, wompi_id):
    """Cambia el estado del pedido según el aviso. Devuelve None (nada cambió) o el resultado.
    Cada UPDATE solo aplica desde ciertos estados, así un aviso repetido no hace nada."""
    with db.db() as con:
        pedido = db.pedido_por_referencia(con, negocio_id, referencia)
        if pedido is None:
            return None  # referencia que no es nuestra: 200 para que Wompi no reintente

        if estado_wompi == "APPROVED":
            if monto != pedido["total"] * 100 or moneda != "COP":
                # El valor pagado no coincide con el pedido: no se despacha, lo revisa una persona.
                # Nunca se baja de APROBADO a REVISAR, ni se vuelve a alertar si ya estaba en REVISAR.
                cur = con.execute("UPDATE pedidos SET estado_pago='REVISAR', wompi_id=? "
                                  "WHERE id=? AND estado_pago NOT IN ('APROBADO', 'REVISAR')",
                                  (wompi_id, pedido["id"]))
                return {"pedido": pedido, "estado": "REVISAR", "tardio": False} if cur.rowcount else None
            cur = con.execute(
                "UPDATE pedidos SET estado_pago='APROBADO', wompi_id=?, pagado=? "
                "WHERE id=? AND estado_pago!='APROBADO'", (wompi_id, db.ahora_utc(), pedido["id"]))
            if cur.rowcount == 0:
                return None
            # El dinero llegó, aunque tarde o tras un rechazo previo (el cliente pudo reintentar
            # con el mismo link): nunca se ignora, pero se confirma con el cliente antes de despachar
            tardio = pedido["estado_pago"] != "PENDIENTE" or pedido["entrega"] == "CANCELADO"
            return {"pedido": pedido, "estado": "APROBADO", "tardio": tardio}

        if estado_wompi in ("DECLINED", "ERROR", "VOIDED"):
            cur = con.execute("UPDATE pedidos SET estado_pago='RECHAZADO', wompi_id=? "
                              "WHERE id=? AND estado_pago='PENDIENTE'", (wompi_id, pedido["id"]))
            if cur.rowcount:
                return {"pedido": pedido, "estado": "RECHAZADO", "tardio": False}
    return None
