"""
DUEÑO: comandos que el dueño le escribe al número del bot desde su "dueno_telefono".
Es un panel por WhatsApp (el panel web de panel.py usa estas mismas funciones):
  pedidos           lo que hay por atender
  pagado 12         ya vi la plata del pedido 12 en mi cuenta -> se avisa a cocina y al cliente
  rechazar 12       el pago del pedido 12 no llegó o es falso -> se avisa al cliente
  salio 12          el domiciliario salió con el pedido 12 -> se avisa al cliente
  cancelar 12       el restaurante cancela el pedido 12 -> se avisa al cliente
  devuelto 12       ya le devolví la plata al cliente del pedido 12
  agotado 3         el producto 3 del menú no se ofrece hasta escribir "disponible 3"
  disponible 3      vuelve a ofrecerlo
  menu              el menú con lo que está agotado
  resumen           ventas de hoy (también "resumen semana" y "resumen mes")
  pausa / reanudar  dejar de tomar pedidos nuevos / volver a tomarlos
  ayuda             esta lista
Solo se aceptan desde el teléfono del dueño. El número de quien escribe es confiable porque
app.py verifica la firma de Meta en cada aviso. Pero el número no prueba que sea el dueño (un celular perdido
o una cuenta de WhatsApp robada), así que por WhatsApp los comandos piden además un PIN:
  pin 123456        abre los comandos por HORAS_DESBLOQUEO horas (el PIN lo crea: python admin.py pin <negocio>)
  bloquear          los cierra ya
"""
import json
import re
from collections import Counter
from datetime import timedelta, timezone

from werkzeug.security import check_password_hash

from . import cola, config, db, horario, notificaciones, pagos, textos, whatsapp
from .calculos import plata

PIN = re.compile(r"pin ([0-9]{6,8})")
HORAS_DESBLOQUEO = 12
INTENTOS_MAX_PIN = 5          # en VENTANA_PIN: 6 dígitos y 5 intentos cada 15 minutos hacen inviable adivinarlo
VENTANA_PIN = 15 * 60
COMANDOS_SIMPLES = ("ayuda", "comandos", "pedidos", "menu", "pausa", "reanudar")
RESUMEN = re.compile(r"resumen(?: (hoy|semana|mes))?")
ACCION = re.compile(r"(pagado|rechazar|salio|cancelar|devuelto|agotado|disponible) #?([0-9]{1,9})")

AYUDA = ("🔧 *Comandos del dueño*\n"
         "*pedidos* - lo que hay por atender\n"
         "*pagado 12* / *rechazar 12* - confirmar o rechazar el pago del pedido 12\n"
         "*salio 12* - avisar al cliente que su pedido va en camino\n"
         "*cancelar 12* - cancelar el pedido 12 y avisarle al cliente\n"
         "*devuelto 12* - ya le devolviste la plata al cliente del pedido 12\n"
         "*agotado 3* / *disponible 3* - quitar o volver a poner el producto 3 del menú\n"
         "*menu* - ver el menú con lo agotado\n"
         "*resumen* - ventas de hoy (o *resumen semana*, *resumen mes*)\n"
         "*pausa* / *reanudar* - dejar de tomar pedidos / volver a tomarlos\n"
         "Cualquier otro mensaje lo trato como si fueras un cliente (sirve para probar el bot).")

ICONO = {"CONTRA_ENTREGA": "💵", "PENDIENTE": "⏳", "APROBADO": "✅", "REVISAR": "⚠️"}


def enviar_avisos(negocio, avisos):
    """Manda a cada cliente el mensaje que generó un comando (desde WhatsApp o desde el panel web)."""
    for telefono, texto in avisos:
        cola.encolar(telefono, whatsapp.enviar, negocio["phone_id"], telefono, texto)


def es_dueno(negocio, telefono):
    return bool(negocio.get("dueno_telefono")) and telefono == negocio["dueno_telefono"]


def mensaje_bloqueado(negocio_id):
    if db.pin_dueno(negocio_id) is None:
        return ("🔒 Este negocio todavía no tiene PIN para los comandos. "
                f"Pídele al administrador del bot que lo cree con: python admin.py pin {negocio_id}")
    return (f"🔒 Por seguridad, primero escribe *pin* y tu PIN (ej: pin 123456). "
            f"Los comandos quedan activos {HORAS_DESBLOQUEO} horas.")


def desbloquear(negocio_id, texto):
    """Respuesta si el texto es "pin ..." o "bloquear"; None si es otra cosa."""
    t = " ".join(texto.lower().split())
    if t == "bloquear":
        db.bloquear_dueno(negocio_id)
        return "🔒 Listo: los comandos quedan cerrados hasta que vuelvas a escribir tu PIN."
    m = PIN.fullmatch(t)
    if not m:
        return None
    intentos = f"pin:{negocio_id}"
    if db.intentos_fallidos(intentos, VENTANA_PIN) >= INTENTOS_MAX_PIN:
        return "🔒 Demasiados intentos. Espera 15 minutos."
    pin_hash = db.pin_dueno(negocio_id)
    if pin_hash is None:
        return mensaje_bloqueado(negocio_id)
    if not check_password_hash(pin_hash, m.group(1)):
        db.registrar_intento_fallido(intentos)
        return "❌ PIN incorrecto."
    db.borrar_intentos(intentos)
    db.desbloquear_dueno(negocio_id, HORAS_DESBLOQUEO)
    return (f"🔓 Listo: tus comandos quedan activos {HORAS_DESBLOQUEO} horas (escribe *bloquear* para cerrarlos "
            "antes). Por seguridad, borra de este chat el mensaje con tu PIN.")


def _normalizar(texto):
    return " ".join(texto.lower().split()).replace("salió", "salio").replace("menú", "menu")


def es_comando(texto):
    """True si manejar() lo trataría como comando. Sirve para pedir el PIN ANTES de ejecutar nada."""
    t = _normalizar(texto)
    return t in COMANDOS_SIMPLES or bool(RESUMEN.fullmatch(t) or ACCION.fullmatch(t))


def manejar(negocio_id, negocio, texto, ahora=None):
    """Devuelve (respuesta_al_dueno, [(telefono_cliente, mensaje), ...]) si el texto es un comando,
    o None si no lo es (y entonces se trata como un mensaje de cliente normal)."""
    t = _normalizar(texto)
    if t in ("ayuda", "comandos"):
        return AYUDA, []
    if t == "pedidos":
        pagos.expirar_pedidos_vencidos()  # que no aparezcan como pendientes links que ya vencieron
        return _listar(negocio_id), []
    if t == "menu":
        return "Así ven el menú tus clientes:\n\n" + textos.texto_menu(negocio, db.agotados(negocio_id)), []
    m = RESUMEN.fullmatch(t)
    if m:
        pagos.expirar_pedidos_vencidos()
        return resumen(negocio_id, negocio, m.group(1) or "hoy", ahora), []
    if t == "pausa":
        db.pausar(negocio_id, True)
        return "⏸️ Listo: no tomo pedidos nuevos. Los que ya están en curso siguen. Escribe *reanudar* para volver.", []
    if t == "reanudar":
        db.pausar(negocio_id, False)
        return "▶️ Listo: vuelvo a tomar pedidos.", []
    m = ACCION.fullmatch(t)
    if not m:
        return None
    accion, numero = m.group(1), int(m.group(2))
    if accion in ("agotado", "disponible"):
        return _agotado(negocio_id, negocio, numero, accion == "agotado"), []
    pedido = db.obtener_pedido(negocio_id, numero)  # el resto de comandos actúan sobre un pedido
    if pedido is None:
        return f"No encuentro el pedido #{numero}.", []
    if accion == "salio":
        return _salio(negocio_id, pedido)
    if accion == "cancelar":
        return _cancelar(negocio_id, pedido)
    if accion == "devuelto":
        return _devuelto(negocio_id, pedido)
    return _decidir_pago(negocio_id, negocio, pedido, accion == "pagado")


def _listar(negocio_id):
    pedidos = db.pedidos_por_atender(negocio_id)
    estado = "⏸️ Bot en PAUSA (escribe *reanudar*)\n\n" if db.esta_pausado(negocio_id) else ""
    devolver = db.pedidos_por_devolver(negocio_id)
    if devolver:
        numeros = ", ".join(f"#{p['id']}" for p in devolver)
        estado += f"💸 Plata por devolver: {numeros}. Cuando la devuelvas escribe: devuelto {devolver[0]['id']}\n\n"
    if not pedidos:
        return estado + "No hay pedidos por atender."
    lineas = [estado + "📋 *Pedidos por atender*"]
    for p in pedidos:
        items = ", ".join(f"{it['cantidad']}x {it['nombre']}" for it in json.loads(p["items"]))
        icono = "🛵" if p["entrega"] == "EN_CAMINO" else ICONO.get(p["estado_pago"], "•")
        entrega = " - EN CAMINO" if p["entrega"] == "EN_CAMINO" else ""
        lineas.append(f"{icono} #{p['id']} {p['nombre']} - {plata(p['total'])} "
                      f"- {p['metodo_pago']} {p['estado_pago']}{entrega}\n   {items}")
        if p["notas"]:
            lineas.append(f"   📝 {p['notas']}")
    return "\n".join(lineas)


def _recordar_devolucion(pedido):
    """Lo que se le recuerda al dueño cuando entró plata de un pedido que no va a salir."""
    if pedido["estado_pago"] == "REVISAR":
        que_hacer = ("A este pedido le entró un pago por otro valor. Revisa en tu panel de Wompi cuánto fue "
                     "y devuélvele el dinero al cliente.")
    else:
        que_hacer = (f"Este pedido ya estaba PAGADO ({plata(pedido['total'])}). "
                     "Devuélvele el dinero al cliente (desde tu panel de Wompi si pagó por link).")
    return f"⚠️ {que_hacer} Cuando lo hagas, toca Ya la devolví en el panel o escribe: devuelto {pedido['id']}"


def _devuelto(negocio_id, pedido):
    if not db.marcar_por_devolver(negocio_id, pedido["id"], False):
        return f"El pedido #{pedido['id']} no tiene plata por devolver.", []
    return f"✅ Listo, anoté que ya devolviste la plata del pedido #{pedido['id']}.", []


def _decidir_pago(negocio_id, negocio, pedido, aprobado):
    pedido_id = pedido["id"]
    if pedido["entrega"] == "CANCELADO":
        return f"El pedido #{pedido_id} está cancelado.", []
    if not db.marcar_pago_manual(negocio_id, pedido_id, "APROBADO" if aprobado else "RECHAZADO"):
        return f"El pedido #{pedido_id} no está esperando pago (estado: {pedido['estado_pago']}).", []
    if aprobado:
        notificaciones.pedido_pagado(negocio, pedido)
        return (f"✅ Pedido #{pedido_id} marcado como pagado. Ya le avisé al cliente.",
                [(pedido["telefono"], "✅ ¡Confirmamos tu pago! Tu pedido ya está en preparación.")])
    if pedido["estado_pago"] == "REVISAR":  # Wompi sí cobró, aunque otro valor: esa plata hay que devolverla
        db.marcar_por_devolver(negocio_id, pedido_id)
        return (f"❌ Pedido #{pedido_id} rechazado. Ya le avisé al cliente.\n{_recordar_devolucion(pedido)}",
                [(pedido["telefono"], "😕 Recibimos un pago por un valor distinto al de tu pedido, así que el pedido "
                                      "no saldrá. Te devolveremos ese dinero. Si tienes dudas, escribe *asesor*. "
                                      "Escribe *hola* para hacer otro pedido.")])
    return (f"❌ Pedido #{pedido_id} rechazado. Ya le avisé al cliente.",
            [(pedido["telefono"], "😕 No pudimos confirmar tu pago, así que el pedido no saldrá. "
                                  "Si crees que es un error, escribe *asesor*. Escribe *hola* para hacer otro pedido.")])


def _salio(negocio_id, pedido):
    """La regla la impone db.marcar_entrega; aquí solo se explica al dueño por qué no se pudo."""
    pedido_id = pedido["id"]
    if not db.marcar_entrega(negocio_id, pedido_id, "EN_CAMINO"):
        if pedido["entrega"] == "CANCELADO":
            return f"El pedido #{pedido_id} está cancelado.", []
        if pedido["estado_pago"] not in db.VENDIDO:
            return (f"El pedido #{pedido_id} todavía no está pagado ({pedido['estado_pago']}). "
                    f"Si ya viste la plata, escribe primero: pagado {pedido_id}"), []
        return f"El pedido #{pedido_id} ya estaba marcado en camino.", []
    cobro = (f" Ten listos {plata(pedido['total'])} en efectivo." if pedido["estado_pago"] == "CONTRA_ENTREGA" else "")
    return (f"🛵 Pedido #{pedido_id} en camino. Ya le avisé al cliente.",
            [(pedido["telefono"], f"🛵 ¡Tu pedido va en camino! Llega en unos minutos.{cobro}")])


def _cancelar(negocio_id, pedido):
    pedido_id = pedido["id"]
    if not db.marcar_entrega(negocio_id, pedido_id, "CANCELADO"):
        return f"El pedido #{pedido_id} ya estaba cancelado.", []
    respuesta = f"🚫 Pedido #{pedido_id} cancelado. Ya le avisé al cliente."
    al_cliente = "😔 Lo sentimos, el restaurante tuvo que cancelar tu pedido."
    if pedido["estado_pago"] in ("APROBADO", "REVISAR"):  # ya pagó: hay que devolverle la plata
        db.marcar_por_devolver(negocio_id, pedido_id)
        respuesta += f"\n{_recordar_devolucion(pedido)}"
        al_cliente += " Te devolveremos el dinero que pagaste."
    al_cliente += " Si tienes dudas, escribe *asesor*. Escribe *hola* para hacer otro pedido."
    return respuesta, [(pedido["telefono"], al_cliente)]


def _agotado(negocio_id, negocio, producto, agotado):
    if producto not in negocio["menu"]:
        return f"No hay producto {producto} en el menú. Escribe *menu* para ver los números."
    db.marcar_agotado(negocio_id, producto, agotado)
    nombre = negocio["menu"][producto]["nombre"]
    if agotado:
        return f"🚫 *{nombre}* marcado como agotado. Escribe *disponible {producto}* cuando vuelva a haber."
    return f"✅ *{nombre}* disponible de nuevo."


def resumen(negocio_id, negocio, periodo, ahora=None):
    ahora = ahora or horario.ahora_en(negocio)
    inicio = ahora.replace(hour=0, minute=0, second=0, microsecond=0)
    if periodo == "semana":
        inicio -= timedelta(days=6)
    elif periodo == "mes":
        inicio = inicio.replace(day=1)
    pedidos = db.pedidos_desde(negocio_id, inicio.astimezone(timezone.utc).isoformat(timespec="seconds"))

    ventas = [p for p in pedidos if p["estado_pago"] in db.VENDIDO and p["entrega"] != "CANCELADO"]
    pendientes = [p for p in pedidos if p["estado_pago"] in db.ESPERANDO_PAGO and p["entrega"] != "CANCELADO"]
    cancelados = [p for p in pedidos if p["entrega"] == "CANCELADO"]
    titulo = {"hoy": "hoy", "semana": "últimos 7 días", "mes": "este mes"}[periodo]
    if not ventas and not pendientes:
        return f"📊 *Resumen de {titulo}*\nTodavía no hay pedidos."

    total = sum(p["total"] for p in ventas)
    por_metodo = Counter()
    productos = Counter()
    for p in ventas:
        por_metodo[p["metodo_pago"]] += p["total"]
        for it in json.loads(p["items"]):
            productos[it["nombre"]] += it["cantidad"]

    lineas = [f"📊 *Resumen de {titulo}*",
              f"Pedidos: {len(ventas)}   Vendido: *{plata(total)}*"]
    if ventas:
        lineas.append(f"Ticket promedio: {plata(total / len(ventas))}")
    lineas += [f"  {config.NOMBRE_PAGO[m]}: {plata(v)}" for m, v in por_metodo.most_common()]
    if productos:
        lineas += ["", "🏆 Lo más vendido:"]
        lineas += [f"  {cant} x {nombre}" for nombre, cant in productos.most_common(5)]
    if pendientes:
        lineas.append(f"\n⏳ Pagos pendientes: {len(pendientes)} ({plata(sum(p['total'] for p in pendientes))})")
    if cancelados:
        lineas.append(f"🚫 Cancelados: {len(cancelados)}")
    return "\n".join(lineas)
