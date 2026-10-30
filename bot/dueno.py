"""
DUEÑO: comandos que el dueño le escribe al número del bot desde su "dueno_telefono".
Es un panel por WhatsApp, sin página web:
  pedidos       lo que hay por atender
  pagado 12     ya vi la plata del pedido 12 en mi cuenta -> se avisa a cocina y al cliente
  rechazar 12   el pago del pedido 12 no llegó o es falso -> se avisa al cliente
  pausa         no tomar pedidos nuevos (cocina llena, se acabó algo...)
  reanudar      volver a tomar pedidos
  ayuda         esta lista
Solo se aceptan desde el teléfono del dueño. El número de quien escribe es confiable porque
app.py verifica la firma de Meta en cada aviso.
"""
import json
import re

from . import db, notificaciones
from .calculos import plata

AYUDA = ("🔧 *Comandos del dueño*\n"
         "*pedidos* - lo que hay por atender\n"
         "*pagado 12* - confirmar el pago del pedido 12\n"
         "*rechazar 12* - rechazar el pago del pedido 12\n"
         "*pausa* / *reanudar* - dejar de tomar pedidos / volver a tomarlos\n"
         "Cualquier otro mensaje lo trato como si fueras un cliente (sirve para probar el bot).")

ICONO = {"CONTRA_ENTREGA": "💵", "PENDIENTE": "⏳", "APROBADO": "✅", "REVISAR": "⚠️"}


def es_dueno(negocio, telefono):
    return bool(negocio.get("dueno_telefono")) and telefono == negocio["dueno_telefono"]


def manejar(negocio_id, negocio, texto):
    """Devuelve (respuesta_al_dueno, [(telefono_cliente, mensaje), ...]) si el texto es un comando,
    o None si no lo es (y entonces se trata como un mensaje de cliente normal)."""
    t = " ".join(texto.lower().split())
    if t in ("ayuda", "comandos"):
        return AYUDA, []
    if t == "pedidos":
        return _listar(negocio_id), []
    if t == "pausa":
        db.pausar(negocio_id, True)
        return "⏸️ Listo: no tomo pedidos nuevos. Los que ya están en curso siguen. Escribe *reanudar* para volver.", []
    if t == "reanudar":
        db.pausar(negocio_id, False)
        return "▶️ Listo: vuelvo a tomar pedidos.", []
    m = re.fullmatch(r"(pagado|rechazar) #?([0-9]{1,9})", t)
    if m:
        return _decidir_pago(negocio_id, negocio, int(m.group(2)), m.group(1) == "pagado")
    return None


def _listar(negocio_id):
    pedidos = db.pedidos_por_atender(negocio_id)
    estado = "⏸️ Bot en PAUSA (escribe *reanudar*)\n\n" if db.esta_pausado(negocio_id) else ""
    if not pedidos:
        return estado + "No hay pedidos por atender."
    lineas = [estado + "📋 *Pedidos por atender*"]
    for p in pedidos:
        items = ", ".join(f"{it['cantidad']}x {it['nombre']}" for it in json.loads(p["items"]))
        lineas.append(f"{ICONO.get(p['estado_pago'], '•')} #{p['id']} {p['nombre']} - {plata(p['total'])} "
                      f"- {p['metodo_pago']} {p['estado_pago']}\n   {items}")
    return "\n".join(lineas)


def _decidir_pago(negocio_id, negocio, pedido_id, aprobado):
    pedido = db.obtener_pedido(negocio_id, pedido_id)
    if pedido is None:
        return f"No encuentro el pedido #{pedido_id}.", []
    if not db.marcar_pago_manual(negocio_id, pedido_id, "APROBADO" if aprobado else "RECHAZADO"):
        return f"El pedido #{pedido_id} no está esperando pago (estado: {pedido['estado_pago']}).", []
    if aprobado:
        notificaciones.pedido_pagado(negocio, pedido)
        return (f"✅ Pedido #{pedido_id} marcado como pagado. Ya le avisé al cliente.",
                [(pedido["telefono"], "✅ ¡Confirmamos tu pago! Tu pedido ya está en preparación.")])
    return (f"❌ Pedido #{pedido_id} rechazado. Ya le avisé al cliente.",
            [(pedido["telefono"], "😕 No pudimos confirmar tu pago, así que el pedido no saldrá. "
                                  "Si crees que es un error, responde aquí. Escribe *hola* para hacer otro pedido.")])
