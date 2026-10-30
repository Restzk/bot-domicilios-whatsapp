"""
PAGOS: qué métodos ofrece cada negocio, el link de Wompi y el aviso de pago (webhook).
Aquí no se arma ningún mensaje para el cliente: eso está en textos.py.
"""
import hashlib
import hmac
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from . import config, db, notificaciones


# ---------------------------------------------------------------- métodos
def link_configurado(negocio):
    cfg = negocio["pagos"].get("link")
    return bool(cfg and cfg.get("public_key") and cfg.get("integrity_secret") and cfg.get("events_secret"))


def metodos_pago(negocio):
    """Métodos activos, en orden fijo: ['efectivo', 'transferencia', 'link']"""
    activos = []
    for m in ("efectivo", "transferencia", "link"):
        if m == "link":
            if link_configurado(negocio):
                activos.append(m)
        elif negocio["pagos"].get(m):
            activos.append(m)
    return activos


# ---------------------------------------------------------------- link de Wompi
def generar_link_pago(negocio, valor, referencia, ahora=None):
    """Crea el link de Wompi con el valor exacto, la referencia del pedido y una fecha de vencimiento.
    La firma de integridad impide que alguien cambie el valor o el vencimiento en la URL:
    sha256(referencia + valor_en_centavos + moneda + fecha_expiracion + secreto_de_integridad).
    Con expiration-time es Wompi quien bloquea el pago cuando el link vence (no solo nuestra base)."""
    cfg = negocio["pagos"]["link"]
    centavos = valor * 100
    ahora = ahora or datetime.now(timezone.utc)
    expira = (ahora + timedelta(minutes=cfg.get("minutos_expira", 30))).strftime("%Y-%m-%dT%H:%M:%S.000Z")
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
    Se llama en cada mensaje y en cada aviso de pago. En producción conviene además una
    tarea programada, para que no dependa de que alguien escriba."""
    ahora = datetime.now(timezone.utc)
    with db.db() as con:
        for nid, n in config.NEGOCIOS.items():
            cfg = n["pagos"].get("link")
            if not cfg:
                continue
            limite = (ahora - timedelta(minutes=cfg.get("minutos_expira", 30))).isoformat(timespec="seconds")
            con.execute(
                "UPDATE pedidos SET estado_pago='EXPIRADO' WHERE negocio_id=? AND metodo_pago='link'"
                " AND estado_pago='PENDIENTE' AND creado < ?", (nid, limite))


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
    with db.db() as con:
        pedido = con.execute("SELECT * FROM pedidos WHERE referencia=? AND negocio_id=?",
                             (referencia, negocio_id)).fetchone()
        if pedido is None:
            return 200, None  # referencia que no es nuestra: 200 para que Wompi no reintente

        if estado_wompi == "APPROVED":
            if monto != pedido["total"] * 100 or moneda != "COP":
                # El valor pagado no coincide con el pedido: no se despacha, lo revisa una persona.
                # Nunca se baja de APROBADO a REVISAR (un segundo aviso raro no deshace un pago bueno).
                cur = con.execute("UPDATE pedidos SET estado_pago='REVISAR', wompi_id=? "
                                  "WHERE id=? AND estado_pago!='APROBADO'", (tx.get("id"), pedido["id"]))
                if cur.rowcount == 0:
                    return 200, None
                notificaciones.alerta_monto(negocio, pedido, monto)
                return 200, {"pedido": pedido, "estado": "REVISAR", "tardio": False}
            # Idempotencia: solo el primer aviso cambia el estado; los repetidos no hacen nada
            cur = con.execute(
                "UPDATE pedidos SET estado_pago='APROBADO', wompi_id=?, pagado=? "
                "WHERE id=? AND estado_pago!='APROBADO'", (tx.get("id"), db.ahora_utc(), pedido["id"]))
            if cur.rowcount == 0:
                return 200, None
            # El dinero llegó, aunque tarde o tras un rechazo previo (el cliente pudo reintentar
            # con el mismo link): nunca se ignora, pero se confirma con el cliente antes de despachar
            tardio = pedido["estado_pago"] != "PENDIENTE" or pedido["entrega"] == "CANCELADO"
            notificaciones.pedido_pagado(negocio, pedido, tardio)
            return 200, {"pedido": pedido, "estado": "APROBADO", "tardio": tardio}

        if estado_wompi in ("DECLINED", "ERROR", "VOIDED"):
            cur = con.execute("UPDATE pedidos SET estado_pago='RECHAZADO', wompi_id=? "
                              "WHERE id=? AND estado_pago='PENDIENTE'", (tx.get("id"), pedido["id"]))
            if cur.rowcount:
                return 200, {"pedido": pedido, "estado": "RECHAZADO", "tardio": False}
    return 200, None
