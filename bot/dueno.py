"""
DUEÑO: comandos que el dueño le escribe al número del bot desde su "dueno_telefono".
Es un panel por WhatsApp (el panel web de panel.py usa estas mismas funciones):
  pedidos           lo que hay por atender
  pagado 12         ya vi la plata del pedido 12 en mi cuenta -> se avisa a cocina y al cliente
  rechazar 12       el pago del pedido 12 no llegó o es falso -> se avisa al cliente
  salio 12          el domiciliario salió con el pedido 12 -> se avisa al cliente
  entregado 12      el cliente ya recibió el pedido 12 -> suma un sello y se le pide calificar
  cancelar 12       el restaurante cancela el pedido 12 -> se avisa al cliente
  devuelto 12       ya le devolví la plata al cliente del pedido 12
  agotado 3         el producto 3 del menú no se ofrece hasta escribir "disponible 3"
  disponible 3      vuelve a ofrecerlo
  agotado carne desmechada por pollo desmechado
                    se acabó un INGREDIENTE: los productos que lo llevan salen con el reemplazo, y el bot le
                    pregunta al cliente si los quiere así (ver ingredientes.py). Sin "por ..." salen sin él.
  disponible carne desmechada   el ingrediente volvió
  menu              el menú con lo que está agotado
  resumen           ventas de hoy (también "resumen semana" y "resumen mes")
  reporte           el reporte de la semana (el mismo que llega solo cada lunes)
  pausa / reanudar  dejar de tomar pedidos nuevos / volver a tomarlos
  ayuda             esta lista
Solo se aceptan desde el teléfono del dueño. El número de quien escribe es confiable porque
app.py verifica la firma de Meta en cada aviso. Pero el número no prueba que sea el dueño (un celular perdido
o una cuenta de WhatsApp robada), así que por WhatsApp los comandos piden además un PIN:
  pin 123456        abre los comandos por HORAS_DESBLOQUEO horas (el PIN lo crea: python admin.py pin <negocio>)
  bloquear          los cierra ya
"""
import copy
import json
import re
from collections import Counter
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from werkzeug.security import check_password_hash

from . import cola, config, db, fudo, horario, ingredientes, negocios, notificaciones, pagos, textos, whatsapp, zonas
from .calculos import plata, usa_gps

PIN = re.compile(r"pin ([0-9]{6,8})")
HORAS_DESBLOQUEO = 12
INTENTOS_MAX_PIN = 5          # en VENTANA_PIN: 6 dígitos y 5 intentos cada 15 minutos hacen inviable adivinarlo
VENTANA_PIN = 15 * 60
COMANDOS_SIMPLES = ("ayuda", "comandos", "pedidos", "menu", "pausa", "reanudar", "reporte", "zonas", "quitar limite",
                    "zonas con horario", "abrir zonas con horario")
HASTA = r"(?: hasta (?:las )?([0-9]{1,2}(?:[:.][0-9]{2})? *(?:am|pm|a\.? ?m\.?|p\.? ?m\.?)?))?"
CERRAR_ZONA = re.compile(r"cerrar zona (.{1,60}?)" + HASTA)        # por número o por nombre: "cerrar zona sucre"
ABRIR_ZONA = re.compile(r"abrir zona (.{1,60})")
CERRAR_CON_HORARIO = re.compile(r"cerrar zonas con horario" + HASTA)
HORARIO_ZONA = re.compile(r"horario zona (.{1,60}?) hasta ([0-9]{1,2}[:.][0-9]{2})")
QUITAR_HORARIO = re.compile(r"quitar horario zona (.{1,60})")
LIMITE_KM = re.compile(r"limite ([0-9]{1,2}(?:[.,][0-9])?) ?km" + HASTA)
RESUMEN = re.compile(r"resumen(?: (hoy|semana|mes))?")
ACCION = re.compile(r"(pagado|rechazar|salio|listo|entregado|cancelar|devuelto|agotado|disponible) #?([0-9]{1,9})")
# Un ingrediente (tiene que traer al menos una letra: "agotado 3" es el producto 3, no un ingrediente)
AGOTADO_INGREDIENTE = re.compile(r"(?:se )?(?:agot[oó]|agotad[oa]s?) (?=.*[a-zñáéíóú])(.{2,50}?)(?: por (.{2,50}))?")
DISPONIBLE_INGREDIENTE = re.compile(r"(?:disponibles? )(?=.*[a-zñáéíóú])(.{2,50})")

AYUDA = ("🔧 *Comandos del dueño*\n"
         "*pedidos* - lo que hay por atender\n"
         "*pagado 12* / *rechazar 12* - confirmar o rechazar el pago del pedido 12\n"
         "*salio 12* - avisar al cliente que su pedido va en camino\n"
         "*listo 12* - avisar que su pedido para recoger ya está listo\n"
         "*entregado 12* - el cliente ya lo recibió (suma un sello y le pido calificar)\n"
         "*cancelar 12* - cancelar el pedido 12 y avisarle al cliente\n"
         "*devuelto 12* - ya le devolviste la plata al cliente del pedido 12\n"
         "*agotado 3* / *disponible 3* - quitar o volver a poner el producto 3 del menú\n"
         "*agotado carne desmechada por pollo desmechado* - se acabó un ingrediente: los productos que lo llevan "
         "salen con otro (le pregunto al cliente si lo quiere así). *disponible carne desmechada* cuando vuelva\n"
         "*menu* - ver el menú con lo agotado\n"
         "*resumen* - ventas de hoy (o *resumen semana*, *resumen mes*)\n"
         "*reporte* - tu reporte de la semana (llega solo cada lunes)\n"
         "*pausa* / *reanudar* - dejar de tomar pedidos / volver a tomarlos\n"
         "*zonas* - ver qué zonas reciben domicilios ahora\n"
         "*cerrar zona sucre* / *abrir zona sucre* - dejar de enviar a un barrio / volver a enviar (nombre o número)\n"
         "*cerrar zona sucre hasta 22:00* - se vuelve a abrir sola a esa hora\n"
         "*zonas con horario* - los barrios que se cierran solos cada día y a qué hora\n"
         "*cerrar zonas con horario* / *abrir zonas con horario* - cerrarlos todos ya / volver a abrirlos\n"
         "*horario zona sucre hasta 21:30* / *quitar horario zona sucre* - cambiar o quitar su hora de cierre\n"
         "*limite 4 km* (o *limite 4 km hasta 23:00*) / *quitar limite* - no enviar más lejos de 4 km\n"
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
    return (" ".join(texto.lower().split()).replace("salió", "salio").replace("menú", "menu")
            .replace("límite", "limite"))


def es_comando(texto):
    """True si manejar() lo trataría como comando. Sirve para pedir el PIN ANTES de ejecutar nada."""
    t = _normalizar(texto)
    return t in COMANDOS_SIMPLES or any(r.fullmatch(t) for r in (
        RESUMEN, ACCION, CERRAR_ZONA, ABRIR_ZONA, LIMITE_KM, CERRAR_CON_HORARIO, HORARIO_ZONA, QUITAR_HORARIO,
        AGOTADO_INGREDIENTE, DISPONIBLE_INGREDIENTE))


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
        return ("Así ven el menú tus clientes:\n\n" + textos.texto_menu(negocio, db.agotados(negocio_id))
                + ingredientes.texto_para_el_dueno(negocio_id)), []
    m = RESUMEN.fullmatch(t)
    if m:
        pagos.expirar_pedidos_vencidos()
        return resumen(negocio_id, negocio, m.group(1) or "hoy", ahora), []
    if t == "reporte":
        pagos.expirar_pedidos_vencidos()
        return reporte_semanal(negocio_id, negocio, ahora), []
    respuesta = _comando_de_zonas(negocio_id, negocio, t, ahora)
    if respuesta:
        return respuesta, []
    if t == "pausa":
        db.pausar(negocio_id, True)
        return "⏸️ Listo: no tomo pedidos nuevos. Los que ya están en curso siguen. Escribe *reanudar* para volver.", []
    if t == "reanudar":
        db.pausar(negocio_id, False)
        return "▶️ Listo: vuelvo a tomar pedidos.", []
    m = ACCION.fullmatch(t)
    if not m:
        m = AGOTADO_INGREDIENTE.fullmatch(t)
        if m:
            return ingredientes.marcar(negocio_id, negocio, m.group(1), m.group(2)), []
        m = DISPONIBLE_INGREDIENTE.fullmatch(t)
        if m:
            return ingredientes.quitar(negocio_id, m.group(1)), []
        return None
    accion, numero = m.group(1), int(m.group(2))
    if accion in ("agotado", "disponible"):
        return _agotado(negocio_id, negocio, numero, accion == "agotado"), []
    pedido = db.obtener_pedido(negocio_id, numero)  # el resto de comandos actúan sobre un pedido
    if pedido is None:
        return f"No encuentro el pedido #{numero}.", []
    if accion in ("salio", "listo"):  # "listo" es lo natural para un pedido que se recoge; hacen lo mismo
        return _salio(negocio_id, negocio, pedido)
    if accion == "entregado":
        return _entregado(negocio_id, negocio, pedido)
    if accion == "cancelar":
        return _cancelar(negocio_id, pedido)
    if accion == "devuelto":
        return _devuelto(negocio_id, pedido)
    return _decidir_pago(negocio_id, negocio, pedido, accion == "pagado")


def _hasta(texto, negocio, ahora):
    """(hasta_utc, None) o (None, error). Sin texto: sin hora de fin (None, None)."""
    if not texto:
        return None, None
    hasta = zonas.proxima_hora(texto, ahora or horario.ahora_en(negocio))
    return (hasta, None) if hasta else (None, "No entendí la hora. Escríbela así: *22:00* o *10 pm*.")


def _zona_por_texto(negocio, texto):
    """(número, None) o (None, mensaje). Acepta el número o el nombre del barrio ("sucre", "san fer"). Si el nombre
    coincide con varios, se le muestran para que escriba el exacto (nunca se cierra uno al azar)."""
    texto = texto.strip()
    if texto.isdigit():
        num = int(texto)
        return (num, None) if num in negocio["zonas"] else (None, f"No hay zona {num}. Escribe *zonas* para verlas.")
    encontradas = zonas.buscar(negocio, texto)
    if len(encontradas) == 1:
        return encontradas[0], None
    if encontradas:
        opciones = "\n".join(f"  {n}. {negocio['zonas'][n]['nombre']}" for n in encontradas[:8])
        return None, f"Hay varios barrios con «{texto}». Escribe el número o el nombre completo:\n{opciones}"
    cerca = zonas.parecidas(negocio, texto)
    sugerencia = f" ¿Quisiste decir *{negocio['zonas'][cerca[0]]['nombre']}*?" if cerca else ""
    return None, f"No encontré el barrio «{texto}».{sugerencia}"


def _zonas_con_horario(negocio):
    filas = [f"  {z['nombre']}: hasta las {z['horario'][1]}" for _, z in zonas.ordenadas(negocio) if z.get("horario")]
    if not filas:
        return "Ningún barrio tiene hora de cierre propia."
    return ("🕘 *Barrios que se cierran solos cada día*\n" + "\n".join(filas)
            + "\n\nPara cambiar uno: *horario zona sucre hasta 21:30*")


def _comando_de_zonas(negocio_id, negocio, t, ahora=None):
    """cerrar zona / abrir zona / limite km / quitar limite / zonas. None si no es uno de esos."""
    if t == "zonas":
        return estado_zonas(negocio_id, negocio, ahora)
    if t == "zonas con horario":
        return _zonas_con_horario(negocio)
    m = CERRAR_CON_HORARIO.fullmatch(t)
    if m:
        hasta, error = _hasta(m.group(1), negocio, ahora)
        if error:
            return error
        con_horario = [num for num, z in negocio["zonas"].items() if z.get("horario")]
        for num in con_horario:
            db.cerrar(negocio_id, f"zona:{num}", hasta_utc=hasta)
        cuando = f" hasta las {textos.hora_local(negocio, hasta)}" if hasta else ". Escribe *abrir zonas con horario* para volver"
        return f"🚫 Listo: cerré los {len(con_horario)} barrios con horario{cuando}."
    if t == "abrir zonas con horario":
        con_horario = [num for num, z in negocio["zonas"].items() if z.get("horario")]
        for num in con_horario:
            db.abrir(negocio_id, f"zona:{num}")
        return f"✅ Listo: abrí los {len(con_horario)} barrios con horario (igual se cierran solos a su hora)."
    m = HORARIO_ZONA.fullmatch(t) or QUITAR_HORARIO.fullmatch(t)
    if m:
        num, error = _zona_por_texto(negocio, m.group(1))
        if error:
            return error
        hora = m.group(2).replace(".", ":") if m.re is HORARIO_ZONA else None
        if hora and not re.fullmatch(r"([01]?[0-9]|2[0-3]):[0-5][0-9]", hora):
            return "No entendí la hora. Escríbela así: *21:30*."
        negocios.refrescar()  # la copia más nueva: así no se deshace un cambio hecho en el panel
        nuevo = copy.deepcopy(config.NEGOCIOS.get(negocio_id, negocio))
        if num not in nuevo["zonas"]:
            return "Ese barrio ya no existe. Escribe *zonas* para ver la lista."
        if hora:
            nuevo["zonas"][num]["horario"] = ("00:00", hora.zfill(5))
        else:
            nuevo["zonas"][num].pop("horario", None)
        negocios.guardar(negocio_id, nuevo)
        nombre = negocio["zonas"][num]["nombre"]
        return (f"🕘 Listo: *{nombre}* se cierra sola todos los días a las {hora.zfill(5)}." if hora
                else f"✅ Listo: *{nombre}* ya no tiene hora de cierre (sigue el horario del local).")
    m = CERRAR_ZONA.fullmatch(t)
    if m:
        num, error = _zona_por_texto(negocio, m.group(1))
        if error:
            return error
        hasta, error = _hasta(m.group(2), negocio, ahora)
        if error:
            return error
        db.cerrar(negocio_id, f"zona:{num}", hasta_utc=hasta)
        cuando = f" hasta las {textos.hora_local(negocio, hasta)}" if hasta else ". Escribe *abrir zona " + str(num) + "* para volver"
        return f"🚫 Listo: no envío a *{negocio['zonas'][num]['nombre']}*{cuando}."
    m = ABRIR_ZONA.fullmatch(t)
    if m:
        num, error = _zona_por_texto(negocio, m.group(1))
        if error:
            return error
        db.abrir(negocio_id, f"zona:{num}")
        return f"✅ Listo: vuelvo a enviar a *{negocio['zonas'][num]['nombre']}* (según su horario)."
    m = LIMITE_KM.fullmatch(t)
    if m:
        km = float(m.group(1).replace(",", "."))
        if not 0.5 <= km <= 50:
            return "El límite debe estar entre 0,5 y 50 km."
        hasta, error = _hasta(m.group(2), negocio, ahora)
        if error:
            return error
        db.cerrar(negocio_id, "limite_km", valor=km, hasta_utc=hasta)
        cuando = f" hasta las {textos.hora_local(negocio, hasta)}" if hasta else ". Escribe *quitar limite* para volver"
        aviso = "" if usa_gps(negocio) else ("\n(Ojo: solo aplica a quien manda su ubicación, y todavía no tienes "
                                              "precios por km en el panel.)")
        return f"📏 Listo: solo envío hasta *{zonas.km_texto(km)}* del local{cuando}.{aviso}"
    if t == "quitar limite":
        db.abrir(negocio_id, "limite_km")
        return "✅ Listo: ya no hay límite de distancia (aparte de tus precios por km)."
    return None


def estado_zonas(negocio_id, negocio, ahora=None):
    """Qué zonas reciben domicilios en este momento, y por qué no las que no."""
    ahora = ahora or horario.ahora_en(negocio)
    cierres = db.cierres_vigentes(negocio_id)
    lineas = ["📍 *Zonas ahora*"]
    cerradas = 0
    for num, z in zonas.ordenadas(negocio):
        abierta, motivo = zonas.disponible(negocio_id, negocio, num, ahora, cierres=cierres)
        cerradas += not abierta
        if not zonas.muchas(negocio) or not abierta:  # con muchos barrios, solo los que NO reciben (si no, es eterno)
            lineas.append(f"{num}. {z['nombre']}: " + ("✅ abierta" if abierta else f"🚫 {motivo}"))
    if zonas.muchas(negocio):
        lineas.insert(1, f"✅ {len(negocio['zonas']) - cerradas} barrios abiertos · 🚫 {cerradas} sin servicio ahora:")
    if usa_gps(negocio):
        tramos = ", ".join(f"hasta {zonas.km_texto(t['hasta'])} {plata(t['costo'])}"
                           for t in sorted(negocio["tarifas_km"], key=lambda t: t["hasta"]))
        lineas.append(f"🛰️ Por distancia: {tramos}")
    limite = cierres.get("limite_km")
    if limite:
        hasta = f" hasta las {textos.hora_local(negocio, limite['hasta'])}" if limite["hasta"] else ""
        lineas.append(f"📏 Límite: {zonas.km_texto(limite['valor'])}{hasta}")
    return "\n".join(lineas)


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
        items = ", ".join(textos.texto_item(it) for it in json.loads(p["items"]))
        icono = "🛵" if p["entrega"] == "EN_CAMINO" else ICONO.get(p["estado_pago"], "•")
        entrega = " - EN CAMINO" if p["entrega"] == "EN_CAMINO" else ""
        para = f" - ⏰ PARA {textos.hora_local(config.NEGOCIOS[negocio_id], p['para'])}" if p["para"] else ""
        lineas.append(f"{icono} #{p['id']} {p['nombre']} - {plata(p['total'])} "
                      f"- {p['metodo_pago']} {p['estado_pago']}{entrega}{para}\n   {items}")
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
    if not aprobado:
        db.devolver_beneficios()  # si usó un cupón o sellos, los recupera
    if aprobado:
        notificaciones.pedido_pagado(negocio, pedido)
        fudo.programar_envio(negocio_id, pedido_id)  # pagado: a Fudo (si el restaurante lo tiene activo)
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


def _salio(negocio_id, negocio, pedido):
    """La regla la impone db.marcar_entrega; aquí solo se explica al dueño por qué no se pudo.
    Un pedido para recoger usa el mismo paso, pero al cliente se le dice que ya puede pasar por él."""
    pedido_id = pedido["id"]
    recoge = bool(pedido["recoger"])
    if not db.marcar_entrega(negocio_id, pedido_id, "EN_CAMINO"):
        if pedido["entrega"] == "CANCELADO":
            return f"El pedido #{pedido_id} está cancelado.", []
        if pedido["estado_pago"] not in db.VENDIDO:
            return (f"El pedido #{pedido_id} todavía no está pagado ({pedido['estado_pago']}). "
                    f"Si ya viste la plata, escribe primero: pagado {pedido_id}"), []
        return f"El pedido #{pedido_id} ya estaba marcado {'como listo' if recoge else 'en camino'}.", []
    if recoge:
        cobro = (f" Paga {plata(pedido['total'])} {config.COMO_PAGA.get(pedido['metodo_pago'], 'en efectivo')} "
                 "al recogerlo." if pedido["estado_pago"] == "CONTRA_ENTREGA" else "")
        return (f"✅ Pedido #{pedido_id} listo para recoger. Ya le avisé al cliente.",
                [(pedido["telefono"], f"✅ ¡Tu pedido está listo! Pasa por él a {textos.direccion_local(negocio)}."
                                      f"{cobro}")])
    cobro = _cobro_al_salir(pedido)
    return (f"🛵 Pedido #{pedido_id} en camino. Ya le avisé al cliente.",
            [(pedido["telefono"], f"🛵 ¡Tu pedido va en camino! En unos minutos lo tienes en la puerta.{cobro}")])


def _cobro_al_salir(pedido):
    """Lo que se le recuerda al cliente cuando el pedido sale, según cómo va a pagar en la puerta."""
    if pedido["estado_pago"] != "CONTRA_ENTREGA":
        return ""
    valor = plata(pedido["total"])
    if pedido["metodo_pago"] == "tarjeta_entrega":
        return f" Ten lista tu tarjeta para pagar {valor} en el datáfono. {config.AVISO_TARJETA}"
    if pedido["metodo_pago"] == "qr_entrega":
        return f" Ten lista la app de tu banco para pagar {valor} con el QR que lleva el domiciliario."
    return f" Ten listos {valor} en efectivo."


def _entregado(negocio_id, negocio, pedido):
    """El cliente recibió su pedido: se le suma un sello (si el negocio los usa) y se le pide calificar."""
    pedido_id = pedido["id"]
    meta = negocio.get("sellos_meta") or 0
    if not db.marcar_entrega(negocio_id, pedido_id, "ENTREGADO", sumar_sello=bool(meta)):
        if pedido["entrega"] == "CANCELADO":
            return f"El pedido #{pedido_id} está cancelado.", []
        if pedido["entrega"] == "ENTREGADO":
            return f"El pedido #{pedido_id} ya estaba marcado como entregado.", []
        return (f"El pedido #{pedido_id} todavía no está pagado ({pedido['estado_pago']}). "
                f"Si ya viste la plata, escribe primero: pagado {pedido_id}"), []
    if pedido["telefono"].startswith("borrado-"):  # el cliente borró sus datos: no hay a quién escribirle
        return f"✅ Pedido #{pedido_id} entregado.", []
    db.pedir_calificacion(negocio_id, pedido_id, pedido["telefono"])
    al_cliente = ("✅ ¡Tu pedido fue entregado! Gracias por pedirnos 🙌\n\n"
                  "¿Cómo estuvo todo? Responde con un número del *1* al *5* ⭐ (5 es excelente).")
    if meta:
        al_cliente += "\n\n" + textos.texto_sellos(db.sellos(negocio_id, pedido["telefono"]), meta)
    return f"✅ Pedido #{pedido_id} entregado. Le pedí al cliente que califique.", [(pedido["telefono"], al_cliente)]


def _cancelar(negocio_id, pedido):
    pedido_id = pedido["id"]
    if not db.marcar_entrega(negocio_id, pedido_id, "CANCELADO"):
        if pedido["entrega"] == "ENTREGADO":
            return f"El pedido #{pedido_id} ya fue entregado: no se puede cancelar.", []
        return f"El pedido #{pedido_id} ya estaba cancelado.", []
    db.devolver_beneficios()  # si usó un cupón o sellos, los recupera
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
    lineas += _lineas_extra(negocio_id, negocio, ventas, inicio)
    if pendientes:
        lineas.append(f"\n⏳ Pagos pendientes: {len(pendientes)} ({plata(sum(p['total'] for p in pendientes))})")
    if cancelados:
        lineas.append(f"🚫 Cancelados: {len(cancelados)}")
    return "\n".join(lineas)


def _lineas_extra(negocio_id, negocio, ventas, inicio):
    """Lo que el bot hizo por el negocio: ventas extra, descuentos, clientes que vuelven, hora pico y calificación.
    Solo totales: nunca nombres ni teléfonos de clientes."""
    lineas = []
    extra = 0  # pesos que entraron por adiciones y por la sugerencia aceptada
    for p in ventas:
        for it in json.loads(p["items"]):
            extras = sum(e["precio"] for e in it.get("extras") or [])
            extra += extras * it["cantidad"]
            if it.get("sugerido"):
                extra += (it.get("precio", 0) - extras) * it["cantidad"]
    descuentos = sum(p["descuento"] or 0 for p in ventas)
    if extra or descuentos:
        lineas.append("")
    if extra:
        lineas.append(f"💡 Vendido de más por adiciones y sugerencias: *{plata(extra)}*")
    if descuentos:
        lineas.append(f"🎟️ Descuentos dados (cupones y sellos): {plata(descuentos)}")
    # Los pedidos de quien borró sus datos tienen todos la misma marca "borrado-...": se siguen contando igual,
    # así el resumen no cambia cuando alguien ejerce su derecho a borrar
    telefonos = {p["telefono"] for p in ventas}
    if telefonos:
        repiten = db.clientes_que_repiten(negocio_id, telefonos)
        lineas.append(f"🔁 Clientes que ya han pedido más de una vez: {repiten} de {len(telefonos)}")
    if ventas:
        zona = ZoneInfo(negocio["zona_horaria"])
        horas = Counter(datetime.fromisoformat(p["creado"]).astimezone(zona).hour for p in ventas)
        hora, cuantos = horas.most_common(1)[0]
        lineas.append(f"⏰ Hora con más pedidos: {hora % 12 or 12} {'a. m.' if hora < 12 else 'p. m.'} ({cuantos})")
    notas = [c["estrellas"] for c in db.calificaciones_desde(negocio_id, inicio.astimezone(timezone.utc).isoformat(timespec="seconds"))]
    if notas:
        cuantas = "1 opinión" if len(notas) == 1 else f"{len(notas)} opiniones"
        lineas.append(f"⭐ Calificación promedio: {sum(notas) / len(notas):.1f} de 5 ({cuantas})")
    return lineas


def reporte_semanal(negocio_id, negocio, ahora=None):
    """El reporte que le llega al dueño cada lunes (y que puede pedir con *reporte*)."""
    texto = resumen(negocio_id, negocio, "semana", ahora).replace("📊 *Resumen de últimos 7 días*",
                                                                  "📈 *Tu semana con el bot (últimos 7 días)*")
    return texto + "\n\nEscribe *resumen mes* para ver el mes completo."
