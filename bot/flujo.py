"""
FLUJO: la conversación. Es una máquina de estados:
MENU -> CANTIDAD -> (de vuelta a MENU) -> NOMBRE -> ZONA -> DIRECCION -> PAGO
    -> [EFECTIVO] -> CONFIRMAR -> FIN
En CONFIRMAR el cliente puede escribir una nota para la cocina ("sin cebolla") antes de decir SI.
En cualquier momento puede mandar su ubicación de WhatsApp (ver recibir_ubicacion).
El estado de cada cliente se guarda en la base de datos, no en memoria.
"""
import re
import uuid

from . import config, db, horario, notificaciones, pagos, textos
from .calculos import leer_valor, plata, subtotal, total

MAX_TEXTO = 500       # nadie necesita más para pedir; corta mensajes gigantes
MAX_NOMBRE = 60
MAX_DIRECCION = 200
MAX_NOTAS = 200
MAX_POR_PRODUCTO = 20
RESPUESTA_SI = re.compile(r"s|s[ií]+p?|ok|okey|dale|listo|confirmo|claro")
RESPUESTA_NO = re.compile(r"no+|n|cancelar")


def nueva_sesion():
    return {"estado": "MENU", "carrito": {}, "producto": None}


def _con_sesion(negocio_id, telefono, procesar):
    """Carga la sesión, aplica procesar(s) -> (respuesta, s) y la guarda (o la borra si queda en None)."""
    pagos.expirar_pedidos_vencidos()
    s = db.cargar_sesion(negocio_id, telefono)
    respuesta, s = procesar(s)
    if s is None:
        db.borrar_sesion(negocio_id, telefono)
    else:
        db.guardar_sesion(negocio_id, telefono, s)
    return respuesta


def handle_message(negocio_id, telefono, texto, ahora=None):
    """Recibe el mensaje del cliente y devuelve la respuesta del bot."""
    negocio = config.NEGOCIOS[negocio_id]
    ahora = ahora or horario.ahora_en(negocio)
    texto = (texto or "")[:MAX_TEXTO]
    return _con_sesion(negocio_id, telefono,
                       lambda s: _procesar(negocio_id, negocio, telefono, texto, ahora, s))


def _menu(negocio_id, negocio):
    return textos.texto_menu(negocio, db.agotados(negocio_id))


def _crear_pedido(negocio_id, negocio, telefono, s):
    """Guarda el pedido en la base de datos. Devuelve (pedido_id, referencia)."""
    items = [{"nombre": negocio["menu"][n]["nombre"], "cantidad": c} for n, c in s["carrito"].items()]
    referencia = f"{negocio_id}-{uuid.uuid4().hex[:10]}" if s["pago"] == "link" else None
    estado = "CONTRA_ENTREGA" if s["pago"] == "efectivo" else "PENDIENTE"
    pedido_id = db.crear_pedido(negocio_id, telefono, s["nombre"], s["direccion"],
                                negocio["zonas"][s["zona"]]["nombre"], items,
                                total(negocio, s), s["pago"], estado, referencia,
                                s.get("notas"), s.get("ubicacion"))
    return pedido_id, referencia


def _quitar_agotados(negocio_id, negocio, s):
    """Si algo del carrito se agotó mientras el cliente pedía, lo quita. Devuelve los nombres quitados."""
    quitados = [num for num in s["carrito"] if num in db.agotados(negocio_id)]
    for num in quitados:
        del s["carrito"][num]
    return [negocio["menu"][num]["nombre"] for num in quitados]


def _procesar(negocio_id, negocio, telefono, texto, ahora, s):
    """Aplica un mensaje a la conversación. Devuelve (respuesta, sesión).
    Si la sesión devuelta es None, la conversación se borra."""
    t = texto.strip().lower().strip("!¡?¿.,;: ")  # "Hola!" y "si." cuentan igual que "hola" y "si"
    # Solo dígitos 0-9: isdigit() acepta "²" y luego int() revienta
    es_numero = re.fullmatch(r"[0-9]{1,4}", t) is not None

    # Inicio (o reinicio) de conversación: aquí se revisa el horario
    if s is None or t in config.SALUDOS:
        if not horario.esta_abierto(negocio, ahora):
            return horario.mensaje_cerrado(negocio), None
        if db.esta_pausado(negocio_id):  # el dueño escribió "pausa"
            return (f"Hola 👋 Gracias por escribir a {negocio['nombre']}. En este momento no estamos recibiendo "
                    f"pedidos por alta demanda 🙏 Intenta de nuevo en un rato."), None
        return (f"¡Hola! 👋 Bienvenido a {negocio['nombre']}.\n\n" + _menu(negocio_id, negocio),
                nueva_sesion())

    estado = s["estado"]

    if estado == "MENU":
        if t == "0":  # terminar de elegir productos
            if not s["carrito"]:
                return "Tu pedido está vacío. Elige al menos un producto.\n\n" + _menu(negocio_id, negocio), s
            if "nombre" in s:  # volvió desde ZONA a agregar productos: ya tenemos su nombre
                s["estado"] = "ZONA"
                return textos.texto_zonas(negocio), s
            s["estado"] = "NOMBRE"
            return "Perfecto. ¿A nombre de quién es el pedido?", s
        if es_numero and int(t) in negocio["menu"]:
            if int(t) in db.agotados(negocio_id):
                return (f"😔 *{negocio['menu'][int(t)]['nombre']}* está agotado por hoy. "
                        "Escribe otro número, o *0* para terminar."), s
            s["producto"] = int(t)
            s["estado"] = "CANTIDAD"
            return f"¿Cuántas unidades de *{negocio['menu'][int(t)]['nombre']}* quieres?", s
        return ("No entendí 😅. Escribe el número de un producto, o *0* para terminar.\n\n"
                + _menu(negocio_id, negocio)), s

    if estado == "CANTIDAD":
        num = s["producto"]
        ya_lleva = s["carrito"].get(num, 0)
        if ya_lleva >= MAX_POR_PRODUCTO:
            s["estado"] = "MENU"
            return (f"Ya tienes {MAX_POR_PRODUCTO} de ese producto, que es el máximo por pedido. "
                    "Escribe otro número, o *0* para terminar."), s
        if es_numero and 1 <= int(t) and ya_lleva + int(t) <= MAX_POR_PRODUCTO:
            s["carrito"][num] = ya_lleva + int(t)
            s["estado"] = "MENU"
            return "✅ Agregado. ¿Algo más? Escribe otro número, o *0* para terminar el pedido.", s
        return f"Dime una cantidad válida (máximo {MAX_POR_PRODUCTO - ya_lleva}).", s

    if estado == "NOMBRE":
        nombre = " ".join(texto.split())  # sin saltos de línea ni espacios repetidos
        if len(nombre) < 2:
            return "Escribe tu nombre, por favor.", s
        if len(nombre) > MAX_NOMBRE:
            return f"El nombre es muy largo (máximo {MAX_NOMBRE} letras).", s
        s["nombre"] = nombre.title()
        s["estado"] = "ZONA"
        return f"Gracias, {s['nombre']}.\n\n" + textos.texto_zonas(negocio), s

    if estado == "ZONA":
        if t in ("agregar", "mas", "más"):  # volver a sumar productos
            s["estado"] = "MENU"
            return ("Claro, sigue agregando. Escribe el número de un producto, o *0* para terminar.\n\n"
                    + _menu(negocio_id, negocio)), s
        if es_numero and int(t) in negocio["zonas"]:
            zona = negocio["zonas"][int(t)]
            sub = subtotal(negocio, s)
            if sub < zona["minimo"]:
                return (f"Para {zona['nombre']} el pedido mínimo es {plata(zona['minimo'])} y llevas {plata(sub)}.\n"
                        f"Elige otra zona, o escribe *agregar* para sumar más productos."), s
            s["zona"] = int(t)
            s["estado"] = "DIRECCION"
            return f"Entregamos en {zona['nombre']} 👍 ¿Cuál es tu dirección? (calle, número y alguna referencia)", s
        return "No entendí la zona.\n\n" + textos.texto_zonas(negocio), s

    if estado == "DIRECCION":
        direccion = " ".join(texto.split())
        if len(direccion) < 6:
            return "La dirección parece muy corta. Incluye calle, número y alguna referencia.", s
        if len(direccion) > MAX_DIRECCION:
            return f"La dirección es muy larga (máximo {MAX_DIRECCION} caracteres).", s
        s["direccion"] = direccion
        s["estado"] = "PAGO"
        return textos.texto_pagos(negocio), s

    if estado == "PAGO":
        metodos = pagos.metodos_pago(negocio)
        if es_numero and 1 <= int(t) <= len(metodos):
            s["pago"] = metodos[int(t) - 1]
            if s["pago"] == "efectivo":
                s["estado"] = "EFECTIVO"
                return (f"El total es {plata(total(negocio, s))}. ¿Con cuánto vas a pagar? "
                        f"Así te llevamos el cambio. Escribe el valor, o *exacto*."), s
            s["estado"] = "CONFIRMAR"
            return textos.texto_resumen(negocio, s), s
        return "No entendí.\n\n" + textos.texto_pagos(negocio), s

    if estado == "EFECTIVO":
        if t == "exacto":
            s["paga_con"] = total(negocio, s)
        else:
            valor = leer_valor(texto)
            if valor is None or valor < total(negocio, s):
                return f"Escribe un valor igual o mayor al total ({plata(total(negocio, s))}), o *exacto*.", s
            s["paga_con"] = valor
        s["estado"] = "CONFIRMAR"
        return textos.texto_resumen(negocio, s), s

    if estado == "CONFIRMAR":
        if RESPUESTA_SI.fullmatch(t):
            if not horario.esta_abierto(negocio, ahora):  # pudo cerrar mientras pedía
                return ("Uy, acabamos de cerrar y no alcanzamos a tomar tu pedido 😔\n\n"
                        + horario.mensaje_cerrado(negocio)), None
            quitados = _quitar_agotados(negocio_id, negocio, s)  # se agotó algo mientras pedía
            if quitados:
                aviso = f"😔 Se acaba de agotar: {', '.join(quitados)}. Lo quité de tu pedido.\n\n"
                zona = negocio["zonas"][s["zona"]]
                if not s["carrito"] or subtotal(negocio, s) < zona["minimo"]:
                    s["estado"] = "MENU"
                    return (aviso + f"Agrega otro producto (pedido mínimo para {zona['nombre']}: "
                            f"{plata(zona['minimo'])}) y luego escribe *0*.\n\n" + _menu(negocio_id, negocio)), s
                return aviso + textos.texto_resumen(negocio, s), s
            s["pedido_id"], s["referencia"] = _crear_pedido(negocio_id, negocio, telefono, s)
            s["estado"] = "FIN"
            if s["pago"] in ("efectivo", "transferencia"):
                notificaciones.nuevo_pedido(negocio, telefono, s)
            # Con link de pago la cocina se entera cuando Wompi confirma el pago (ver pagos.py)
            return textos.texto_confirmacion(negocio, s), s
        if RESPUESTA_NO.fullmatch(t):
            return "Pedido cancelado. Escribe *hola* para empezar de nuevo.", None
        nota = " ".join(texto.split())
        if len(nota) >= 3 and not es_numero:  # cualquier otro texto es una nota para la cocina
            if len(nota) > MAX_NOTAS:
                return f"La nota es muy larga (máximo {MAX_NOTAS} caracteres). Escríbela más corta.", s
            s["notas"] = nota  # una nota nueva reemplaza la anterior (así se puede corregir)
            return "📝 Anoté tu nota.\n\n" + textos.texto_resumen(negocio, s), s
        return "Responde *SI* para confirmar o *NO* para cancelar.", s

    if estado == "FIN":  # el pedido ya fue creado
        if s.get("pago") == "transferencia":
            return ("Tu pedido está en espera de pago. Cuando pagues, envía la captura del "
                    "comprobante por este chat (como imagen). Escribe *hola* para un pedido nuevo."), s
        if s.get("pago") == "link":
            estado_pago = db.estado_pedido(s["pedido_id"])
            if estado_pago == "APROBADO":
                return "✅ Tu pago ya está confirmado y tu pedido va en camino. Escribe *hola* para un pedido nuevo.", s
            if estado_pago == "PENDIENTE":
                return ("Seguimos esperando la confirmación de tu pago. Apenas llegue te avisamos por aquí. "
                        "Si ya pagaste, puede tardar un par de minutos."), s
            if estado_pago == "REVISAR":
                return "Estamos revisando tu pago. El negocio se comunicará contigo en breve.", s
            return "Tu pago no se completó. Escribe *hola* para hacer el pedido de nuevo.", None  # EXPIRADO o RECHAZADO
        return "Escribe *hola* para hacer un nuevo pedido.", None

    return "Escribe *hola* para hacer un nuevo pedido.", None  # estado desconocido: se reinicia


def recibir_comprobante(negocio_id, telefono, media_id):
    """Se llama cuando el cliente manda una imagen. Busca su transferencia pendiente en la base de datos.
    Ojo: esto NO confirma el pago. Una persona del negocio debe verlo en su banco."""
    negocio = config.NEGOCIOS[negocio_id]
    pedido = db.transferencia_pendiente(negocio_id, telefono)
    if pedido is None:
        return "Gracias por la imagen. No tenemos un pago pendiente tuyo. Escribe *hola* para hacer un pedido."
    db.guardar_comprobante(pedido["id"], media_id)
    notificaciones.comprobante_recibido(negocio, pedido, media_id)
    return "✅ Recibimos tu comprobante. El negocio lo verifica y te confirma el despacho."


def recibir_ubicacion(negocio_id, telefono, latitud, longitud, direccion=None):
    """Se llama cuando el cliente manda su ubicación con el clip de WhatsApp.
    Se guarda como "lat,lon" y el dueño la recibe como link de Google Maps."""
    try:
        lat, lon = float(latitud), float(longitud)
    except (TypeError, ValueError):
        return "No pude leer esa ubicación. Escribe tu dirección, por favor."
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return "No pude leer esa ubicación. Escribe tu dirección, por favor."
    ubicacion = f"{lat:.6f},{lon:.6f}"
    direccion = " ".join((direccion or "").split())[:MAX_DIRECCION]
    negocio = config.NEGOCIOS[negocio_id]

    def procesar(s):
        if s is None:
            return "📍 ¡Gracias! Escribe *hola* para hacer tu pedido.", None
        if s["estado"] == "FIN":  # pedido ya hecho: se le pasa al dueño para que el domiciliario lo encuentre
            if s.get("pedido_id"):
                pedido = db.obtener_pedido(negocio_id, s["pedido_id"])
                if pedido:
                    db.guardar_ubicacion(pedido["id"], ubicacion)
                    notificaciones.ubicacion_recibida(negocio, pedido, ubicacion)
                    return "📍 ¡Gracias! Le pasamos tu ubicación al negocio.", s
            return "📍 ¡Gracias! Escribe *hola* para hacer un pedido nuevo.", s
        s["ubicacion"] = ubicacion
        if s["estado"] == "DIRECCION":
            if len(direccion) >= 6:  # WhatsApp a veces manda también la dirección escrita del lugar
                s["direccion"] = direccion
                s["estado"] = "PAGO"
                return f"📍 Ubicación recibida: {direccion}\n\n" + textos.texto_pagos(negocio), s
            return ("📍 ¡Ubicación recibida! Ahora escribe la dirección o una referencia "
                    "(barrio, casa, apto) para que el domiciliario te encuentre."), s
        if s["estado"] == "CONFIRMAR":
            return "📍 Ubicación agregada.\n\n" + textos.texto_resumen(negocio, s), s
        return "📍 ¡Gracias! La guardo para tu pedido. Sigamos donde íbamos 🙂", s

    return _con_sesion(negocio_id, telefono, procesar)
