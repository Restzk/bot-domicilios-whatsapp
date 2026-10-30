"""
NOTIFICACIONES: los avisos que recibe el negocio (cocina o dueño).
Siempre se imprimen en consola (sirve en el simulador y queda en los logs del hosting) y, si el negocio
tiene "dueno_telefono", también le llegan por WhatsApp desde el número del bot.

Ojo con la regla de 24 horas de Meta: el bot solo puede escribirle al dueño si el dueño le escribió
al bot en las últimas 24 h. Por eso conviene que el dueño mande *pedidos* al abrir cada día.
"""
import json

from . import config, whatsapp
from .calculos import plata, total
from .textos import texto_cambio


def _avisar(negocio, texto, imagen=None):
    print(f"\n{texto}\n")
    dueno = negocio.get("dueno_telefono")
    if not dueno:
        return
    if imagen and whatsapp.reenviar_imagen(negocio["phone_id"], dueno, imagen, texto):
        return
    whatsapp.enviar(negocio["phone_id"], dueno, texto)


def nuevo_pedido(negocio, telefono, s):
    """Pedido confirmado con efectivo o transferencia."""
    zona = negocio["zonas"][s["zona"]]
    valor = plata(total(negocio, s))
    if s["pago"] == "efectivo":
        pago = f"COBRAR AL ENTREGAR {valor}{texto_cambio(negocio, s)}"
    else:
        pago = f"{config.NOMBRE_PAGO[s['pago']]} {valor}  (PENDIENTE: no despachar hasta ver el pago)"
    lineas = [f"🛵 [NUEVO PEDIDO #{s['pedido_id']}] {negocio['nombre']}",
              f"  cliente: {s['nombre']}  tel: {telefono}",
              f"  entrega: {zona['nombre']}, {s['direccion']}"]
    lineas += [f"  {cant} x {negocio['menu'][num]['nombre']}" for num, cant in s["carrito"].items()]
    lineas.append(f"  pago: {pago}")
    if s["pago"] == "transferencia":
        lineas.append(f"  Cuando veas la plata en tu cuenta escribe: pagado {s['pedido_id']}")
    _avisar(negocio, "\n".join(lineas))


def pedido_pagado(negocio, pedido, tardio=False):
    """Pago aprobado (por Wompi o confirmado a mano por el dueño): ya se puede preparar y despachar."""
    lineas = [f"✅ [PEDIDO PAGADO #{pedido['id']}] {negocio['nombre']}  -> preparar y despachar"]
    if tardio:
        lineas.append("  OJO: el pago llegó con el pedido vencido o rechazado. Confirma con el cliente antes de despachar.")
    lineas += [f"  cliente: {pedido['nombre']}  tel: {pedido['telefono']}",
               f"  entrega: {pedido['zona']}, {pedido['direccion']}"]
    lineas += [f"  {it['cantidad']} x {it['nombre']}" for it in json.loads(pedido["items"])]
    lineas.append(f"  total: {plata(pedido['total'])}  ({config.NOMBRE_PAGO[pedido['metodo_pago']]})")
    _avisar(negocio, "\n".join(lineas))


def alerta_monto(negocio, pedido, monto_centavos):
    _avisar(negocio, f"⚠️ [ALERTA] {negocio['nombre']} pedido #{pedido['id']}: Wompi cobró "
                     f"{plata(monto_centavos / 100)} y el pedido vale {plata(pedido['total'])}. Revisar a mano.\n"
                     f"Si está bien escribe: pagado {pedido['id']}   — si no: rechazar {pedido['id']}")


def comprobante_recibido(negocio, pedido, media_id):
    _avisar(negocio,
            f"🧾 [COMPROBANTE] {negocio['nombre']} pedido #{pedido['id']} cliente={pedido['nombre']} "
            f"tel={pedido['telefono']} valor={plata(pedido['total'])}\n"
            f"¡No te fíes de la captura! Revisa tu banco/Nequi y luego escribe: "
            f"pagado {pedido['id']}  o  rechazar {pedido['id']}",
            imagen=media_id)
