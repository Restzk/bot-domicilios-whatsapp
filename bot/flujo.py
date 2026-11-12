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
MAX_CAMBIO = 200_000  # "pago con" más de esto por encima del total es casi seguro un error al escribir
RESPUESTA_SI = re.compile(r"s|s[ií]+p?|ok|okey|dale|listo|confirmo|claro")
RESPUESTA_NO = re.compile(r"no+|n|cancelar")
# Lo que devuelve WhatsApp cuando el cliente toca una opción de una lista (ver textos.menu_cliente)
OPCION_DE_LISTA = re.compile(r"lista:(producto|productos|categoria|categorias|terminar)(?::([0-9]{1,4}))?(?::([0-9]{1,4}))?")
VOLVER = ("volver", "atras", "atrás", "categorias", "categorías")
# Pedir una persona. Donde el cliente escribe texto libre, solo cuenta el mensaje exacto: "hablar con el portero"
# es una nota para el domiciliario y "Queja" podría ser parte de una dirección
PERSONA_EN_FRASE = re.compile(r"\b(asesora?|ayuda|reclamo|queja|humano|agente|hablar con)\b")
PERSONA_EXACTA = re.compile(r"(un |una )?(asesora?|ayuda|reclamo|queja|humano|agente|persona)"
                            r"|hablar con (alguien|una persona|un asesor|una asesora)")
TEXTO_LIBRE = ("NOMBRE", "DIRECCION", "CONFIRMAR")
# El nombre, la dirección y las notas le llegan al dueño desde el número del bot: un enlace ahí parecería enviado
# por el bot (phishing). Nadie necesita un enlace para pedir comida, así que no se aceptan.
# La terminación cuenta si después NO sigue otra letra o número: así también caen nequi.com.ar (le sigue un punto),
# "nequi.com, ya" (una coma) y "(nequi.co)". Incluye terminaciones de países vecinos y otras muy usadas en estafas.
# Se dejan fuera las de 2 letras que son palabras comunes en español (es, la, el, de, do) para no bloquear direcciones
# como "Urb.La Floresta". Es una lista negra: si aparece una terminación nueva que se cuele, se agrega aquí.
ENLACE = re.compile(
    r"https?://|www\.|\b[a-z0-9-]+\.(?:com|co|net|org|io|me|ly|gl|xyz|info|link|app|site|online|store|shop|top|click"
    r"|ru|cn|tk|biz|live|pro|lat|vip|fun|icu|lol|club|bet|win|pw|cyou|sbs|cfd|ink|work"
    r"|ar|mx|pe|cl|ec|ve|bo|py|uy|br|us|uk|tv|ai|cc|ws|gt|hn|sv|ni|cr|pa|cu|pr)(?![a-z0-9-])", re.IGNORECASE)
SIN_ENLACES = "🔒 Por seguridad no aceptamos enlaces aquí. Escríbelo sin el enlace, por favor."


def nueva_sesion():
    # "sesion" identifica esta conversación: la base no deja que cree más de un pedido
    return {"estado": "MENU", "carrito": {}, "producto": None, "sesion": uuid.uuid4().hex}


def _con_sesion(negocio_id, telefono, procesar):
    """Carga la sesión, aplica procesar(s) -> (respuesta, s) y la guarda (o la borra si queda en None)."""
    pagos.expirar_si_toca()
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


def _menu(negocio_id, negocio, s=None, pagina=1):
    s = s or {}
    return textos.menu_cliente(negocio, db.agotados(negocio_id), s.get("categoria"), bool(s.get("carrito")), pagina)


def _elegir_producto(negocio_id, negocio, n, s):
    if n not in negocio["menu"]:
        return "Ese producto ya no está en el menú. Elige otro.\n\n" + _menu(negocio_id, negocio, s), s
    if n in db.agotados(negocio_id):
        return (f"😔 *{negocio['menu'][n]['nombre']}* está agotado por hoy. "
                "Escribe otro número, o *0* para terminar."), s
    s["producto"] = n
    s["estado"] = "CANTIDAD"
    return f"¿Cuántas unidades de *{negocio['menu'][n]['nombre']}* quieres?", s


def _terminar_de_elegir(negocio_id, negocio, s):
    if not s["carrito"]:
        return "Tu pedido está vacío. Elige al menos un producto.\n\n" + _menu(negocio_id, negocio, s), s
    s.pop("categoria", None)
    if "nombre" in s:  # volvió desde ZONA a agregar productos: ya tenemos su nombre
        s["estado"] = "ZONA"
        return textos.texto_zonas(negocio), s
    s["estado"] = "NOMBRE"
    return "Perfecto. ¿A nombre de quién es el pedido?", s


def _opcion_de_lista(negocio_id, negocio, elegida, estado, s):
    """El cliente tocó una opción de una lista. Puede ser una lista vieja del chat: por eso solo sirve mientras
    está eligiendo productos (si no, "Pizza" podría quedar guardado como su nombre o su dirección)."""
    if estado not in ("MENU", "CANTIDAD"):
        return "Esa lista ya pasó 🙂 Responde a la última pregunta, o escribe *hola* para empezar de nuevo.", s
    s["estado"] = "MENU"
    accion, a, b = elegida.groups()
    if accion == "producto" and a:
        return _elegir_producto(negocio_id, negocio, int(a), s)
    if accion == "terminar":
        return _terminar_de_elegir(negocio_id, negocio, s)
    if accion == "categoria" and a:
        grupos = list(textos.categorias(negocio))
        if 1 <= int(a) <= len(grupos):
            s["categoria"] = grupos[int(a) - 1]
        return _menu(negocio_id, negocio, s, int(b or 1)), s
    if accion == "categorias":
        s.pop("categoria", None)
    return _menu(negocio_id, negocio, s, int(a or 1)), s


def _crear_pedido(negocio_id, negocio, telefono, s):
    """Guarda el pedido en la base de datos. Devuelve (pedido_id, referencia, nuevo)."""
    items = [{"nombre": negocio["menu"][n]["nombre"], "cantidad": c} for n, c in s["carrito"].items()]
    referencia = f"{negocio_id}-{uuid.uuid4().hex[:10]}" if s["pago"] == "link" else None
    estado = "CONTRA_ENTREGA" if s["pago"] == "efectivo" else "PENDIENTE"
    return db.crear_pedido(negocio_id, telefono, s["nombre"], s["direccion"],
                           negocio["zonas"][s["zona"]]["nombre"], items,
                           total(negocio, s), s["pago"], estado, referencia,
                           s.get("notas"), s.get("ubicacion"), s.get("sesion"))


def _quitar_agotados(negocio_id, negocio, s):
    """Si algo del carrito se agotó mientras el cliente pedía, lo quita. Devuelve los nombres quitados."""
    agotados = db.agotados(negocio_id)
    quitados = [num for num in s["carrito"] if num in agotados]
    for num in quitados:
        del s["carrito"][num]
    return [negocio["menu"][num]["nombre"] for num in quitados]


def _estado_del_pedido(negocio_id, s):
    """Respuesta cuando el cliente escribe después de hacer su pedido: siempre según lo que dice la
    base de datos (el dueño pudo confirmar, despachar o cancelar, o Wompi pudo aprobar o rechazar)."""
    pedido = db.obtener_pedido(negocio_id, s["pedido_id"]) if s.get("pedido_id") else None
    if pedido is None:
        return "Escribe *hola* para hacer un nuevo pedido.", None
    if pedido["entrega"] == "CANCELADO":
        return (f"Tu pedido #{pedido['id']} fue cancelado por el restaurante. "
                "Escribe *hola* para hacer otro pedido."), None
    if pedido["entrega"] == "EN_CAMINO":
        return "🛵 Tu pedido va en camino. Escribe *hola* para hacer un pedido nuevo.", s
    estado = pedido["estado_pago"]
    if estado in db.VENDIDO:
        confirmado = "✅ Tu pago ya está confirmado y tu" if estado == "APROBADO" else "👨‍🍳 Tu"
        return f"{confirmado} pedido está en preparación. Te avisamos cuando salga.", s
    if estado == "REVISAR":
        return "Estamos revisando tu pago. El negocio se comunicará contigo en breve.", s
    if estado == "PENDIENTE" and pedido["metodo_pago"] == "transferencia":
        return ("Tu pedido está en espera de pago. Cuando pagues, envía la captura del "
                "comprobante por este chat (como imagen). Escribe *hola* para un pedido nuevo."), s
    if estado == "PENDIENTE":
        return ("Seguimos esperando la confirmación de tu pago. Apenas llegue te avisamos por aquí. "
                "Si ya pagaste, puede tardar un par de minutos."), s
    return "Tu pago no se completó. Escribe *hola* para hacer el pedido de nuevo.", None  # EXPIRADO o RECHAZADO


def _ajustar_a_cambios_del_menu(negocio_id, negocio, s):
    """El dueño puede borrar productos o zonas desde el panel mientras alguien está pidiendo.
    Se quita del carrito lo que ya no existe y, si hace falta, se devuelve al cliente al paso que corresponde.
    Devuelve el mensaje para el cliente, o None si no cambió nada que le afecte."""
    if s["estado"] in ("FIN", "BORRAR_DATOS"):
        return None
    s["carrito"] = {num: cant for num, cant in s["carrito"].items() if num in negocio["menu"]}
    if s.get("categoria") not in textos.categorias(negocio) or not textos.usa_categorias(negocio):
        s.pop("categoria", None)
    if not s["carrito"] and s["estado"] not in ("MENU", "CANTIDAD"):
        s["estado"] = "MENU"
        return "El menú cambió y tu pedido quedó vacío 😅 Elige de nuevo.\n\n" + _menu(negocio_id, negocio, s)
    if s["estado"] == "CANTIDAD" and s["producto"] not in negocio["menu"]:
        s["estado"] = "MENU"
        return "Ese producto ya no está en el menú. Elige otro.\n\n" + _menu(negocio_id, negocio, s)
    if "zona" in s and s["zona"] not in negocio["zonas"]:
        del s["zona"]
        if s["estado"] in ("DIRECCION", "PAGO", "EFECTIVO", "CONFIRMAR"):
            s["estado"] = "ZONA"
            return "Las zonas de entrega cambiaron. Elige de nuevo la tuya.\n\n" + textos.texto_zonas(negocio)
    return None


def _borrar_datos(negocio_id, negocio, telefono):
    if db.tiene_pedido_activo(negocio_id, telefono):
        return ("Tienes un pedido en curso, así que todavía necesitamos tus datos para entregarlo o verificar "
                "el pago. Escribe *borrar mis datos* de nuevo cuando lo recibas.")
    cantidad = db.borrar_datos_cliente(negocio_id, telefono)
    notificaciones.datos_borrados(negocio, telefono, cantidad)
    return ("🗑️ Listo, borramos tus datos de este negocio. Si vuelves a escribir, empezamos de cero. "
            "¡Gracias!")


def _pide_persona(t, s):
    if s is not None and s["estado"] in TEXTO_LIBRE:
        return PERSONA_EXACTA.fullmatch(t) is not None
    return PERSONA_EXACTA.fullmatch(t) is not None or PERSONA_EN_FRASE.search(t) is not None


def _pedir_persona(negocio_id, negocio, telefono, ahora, s):
    """El restaurante se entera por el panel y por WhatsApp; la conversación del cliente queda donde iba."""
    datos = s or {}
    if db.pedir_persona(negocio_id, telefono, datos.get("nombre"), datos.get("pedido_id")):
        notificaciones.persona_pedida(negocio, telefono, datos.get("nombre"), datos.get("pedido_id"))
    pidiendo = s is not None and s["estado"] != "FIN"
    return textos.texto_persona(negocio, horario.esta_abierto(negocio, ahora), pidiendo), s


def _procesar(negocio_id, negocio, telefono, texto, ahora, s):
    """Aplica un mensaje a la conversación. Devuelve (respuesta, sesión).
    Si la sesión devuelta es None, la conversación se borra."""
    t = texto.strip().lower().strip("!¡?¿.,;: ")  # "Hola!" y "si." cuentan igual que "hola" y "si"
    # El número que escribió el cliente, o None. Solo dígitos 0-9: isdigit() acepta "²" y int() revienta
    n = int(t) if re.fullmatch(r"[0-9]{1,4}", t) else None

    # Derecho a borrar sus datos (Ley 1581): funciona en cualquier momento, aunque el negocio esté cerrado
    if t in ("borrar mis datos", "borrar datos"):
        # Se recuerda en qué paso iba (None si no había conversación) para volver ahí si no confirma
        espera = {**(s or nueva_sesion()), "estado": "BORRAR_DATOS", "volver_a": s["estado"] if s else None}
        return ("¿Seguro que quieres borrar tus datos (nombre, teléfono, dirección) de este negocio? "
                "Responde *BORRAR* para confirmar, o cualquier otra cosa para seguir."), espera
    if s is not None and s["estado"] == "BORRAR_DATOS":
        if t == "borrar":
            return _borrar_datos(negocio_id, negocio, telefono), None
        volver_a = s.pop("volver_a", None)
        if volver_a is None:
            return "Listo, no borramos nada. Escribe *hola* para ver el menú.", None
        s["estado"] = volver_a
        return "Listo, no borramos nada. Sigamos donde íbamos 🙂", s

    # Hablar con una persona: funciona en cualquier momento, aunque el negocio esté cerrado o en pausa
    if _pide_persona(t, s):
        return _pedir_persona(negocio_id, negocio, telefono, ahora, s)

    # Inicio (o reinicio) de conversación: aquí se revisa el horario
    if s is None or t in config.SALUDOS:
        if not horario.esta_abierto(negocio, ahora):
            return horario.mensaje_cerrado(negocio), None
        if db.esta_pausado(negocio_id):  # el dueño escribió "pausa"
            return (f"Hola 👋 Gracias por escribir a {negocio['nombre']}. En este momento no estamos recibiendo "
                    f"pedidos por alta demanda 🙏 Intenta de nuevo en un rato."), None
        # El aviso de tratamiento de datos (Ley 1581) va al inicio de cada conversación
        return (f"¡Hola! 👋 Bienvenido a {negocio['nombre']}.\n\n{textos.texto_aviso_privacidad(negocio)}"
                "👤 Escribe *asesor* para hablar con una persona.\n\n"
                + _menu(negocio_id, negocio),
                nueva_sesion())

    cambio = _ajustar_a_cambios_del_menu(negocio_id, negocio, s)
    if cambio:
        return cambio, s
    estado = s["estado"]

    elegida = OPCION_DE_LISTA.fullmatch(t)
    if elegida:
        return _opcion_de_lista(negocio_id, negocio, elegida, estado, s)

    if estado == "MENU":
        if n == 0:  # terminar de elegir productos
            return _terminar_de_elegir(negocio_id, negocio, s)
        if textos.usa_categorias(negocio):
            if t in VOLVER:
                s.pop("categoria", None)
                return _menu(negocio_id, negocio, s), s
            if "categoria" not in s:  # está viendo las categorías: el número es el de la categoría
                grupos = list(textos.categorias(negocio))
                if n is not None and 1 <= n <= len(grupos):
                    s["categoria"] = grupos[n - 1]
                    return _menu(negocio_id, negocio, s), s
                return ("No entendí 😅. Escribe el número de una categoría, o *0* para terminar.\n\n"
                        + _menu(negocio_id, negocio, s)), s
        if n in negocio["menu"]:
            return _elegir_producto(negocio_id, negocio, n, s)
        return ("No entendí 😅. Escribe el número de un producto, o *0* para terminar.\n\n"
                + _menu(negocio_id, negocio, s)), s

    if estado == "CANTIDAD":
        num = s["producto"]
        ya_lleva = s["carrito"].get(num, 0)
        if ya_lleva >= MAX_POR_PRODUCTO:
            s["estado"] = "MENU"
            texto = (f"Ya tienes {MAX_POR_PRODUCTO} de ese producto, que es el máximo por pedido. "
                     "Escribe otro número, o *0* para terminar.")
            return _menu(negocio_id, negocio, s).con_texto(texto, texto), s
        if n is not None and 1 <= n and ya_lleva + n <= MAX_POR_PRODUCTO:
            s["carrito"][num] = ya_lleva + n
            s["estado"] = "MENU"
            if textos.usa_categorias(negocio):  # vuelve a las categorías para que siga eligiendo
                s.pop("categoria", None)
                return "✅ Agregado. ¿Algo más? Elige otra categoría, o *0* para terminar.\n\n" + _menu(negocio_id, negocio, s), s
            return _menu(negocio_id, negocio, s).con_texto(
                "✅ Agregado. ¿Algo más? Escribe otro número, o *0* para terminar el pedido.",
                "✅ Agregado. ¿Algo más? Toca *Ver menú* para agregar otro producto o terminar tu pedido."), s
        return f"Dime una cantidad válida (máximo {MAX_POR_PRODUCTO - ya_lleva}).", s

    if estado == "NOMBRE":
        nombre = " ".join(texto.split())  # sin saltos de línea ni espacios repetidos
        if len(nombre) < 2:
            return "Escribe tu nombre, por favor.", s
        if ENLACE.search(nombre):
            return SIN_ENLACES, s
        if len(nombre) > MAX_NOMBRE:
            return f"El nombre es muy largo (máximo {MAX_NOMBRE} letras).", s
        s["nombre"] = nombre.title()
        s["estado"] = "ZONA"
        return f"Gracias, {s['nombre']}.\n\n" + textos.texto_zonas(negocio), s

    if estado == "ZONA":
        if t in ("agregar", "mas", "más"):  # volver a sumar productos
            s["estado"] = "MENU"
            return ("Claro, sigue agregando. Elige otro producto, o escribe *0* para terminar.\n\n"
                    + _menu(negocio_id, negocio, s)), s
        if n in negocio["zonas"]:
            zona = negocio["zonas"][n]
            sub = subtotal(negocio, s)
            if sub < zona["minimo"]:
                return (f"Para {zona['nombre']} el pedido mínimo es {plata(zona['minimo'])} y llevas {plata(sub)}.\n"
                        f"Elige otra zona, o escribe *agregar* para sumar más productos."), s
            s["zona"] = n
            s["estado"] = "DIRECCION"
            return f"Entregamos en {zona['nombre']} 👍 ¿Cuál es tu dirección? (calle, número y alguna referencia)", s
        return "No entendí la zona.\n\n" + textos.texto_zonas(negocio), s

    if estado == "DIRECCION":
        direccion = " ".join(texto.split())
        if len(direccion) < 6:
            return "La dirección parece muy corta. Incluye calle, número y alguna referencia.", s
        if len(direccion) > MAX_DIRECCION:
            return f"La dirección es muy larga (máximo {MAX_DIRECCION} caracteres).", s
        if ENLACE.search(direccion):
            return SIN_ENLACES, s
        s["direccion"] = direccion
        s["estado"] = "PAGO"
        return textos.texto_pagos(negocio), s

    if estado == "PAGO":
        metodos = pagos.metodos_pago(negocio)
        if n is not None and 1 <= n <= len(metodos):
            s["pago"] = metodos[n - 1]
            if s["pago"] == "efectivo":
                s["estado"] = "EFECTIVO"
                return (f"El total es {plata(total(negocio, s))}. ¿Con cuánto vas a pagar? "
                        f"Así te llevamos el cambio. Escribe el valor, o *exacto*."), s
            s["estado"] = "CONFIRMAR"
            return textos.texto_resumen(negocio, s), s
        return "No entendí.\n\n" + textos.texto_pagos(negocio), s

    if estado == "EFECTIVO":
        valor_total = total(negocio, s)
        if t == "exacto":
            s["paga_con"] = valor_total
        else:
            valor = leer_valor(texto)
            if valor is None or valor < valor_total:
                return f"Escribe un valor igual o mayor al total ({plata(valor_total)}), o *exacto*.", s
            if valor > valor_total + MAX_CAMBIO:
                return (f"{plata(valor)} parece demasiado para un total de {plata(valor_total)}. "
                        f"Escribe solo el billete o valor con el que vas a pagar (ej: 50000), o *exacto*."), s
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
                            f"{plata(zona['minimo'])}) y luego escribe *0*.\n\n" + _menu(negocio_id, negocio, s)), s
                return aviso + textos.texto_resumen(negocio, s), s
            s["pedido_id"], s["referencia"], nuevo = _crear_pedido(negocio_id, negocio, telefono, s)
            s["estado"] = "FIN"
            # Si nuevo es False, otro mensaje de este mismo cliente ya creó el pedido y avisó a la cocina.
            # Con link de pago la cocina se entera cuando Wompi confirma el pago (ver pagos.py)
            if nuevo and s["pago"] in ("efectivo", "transferencia"):
                notificaciones.nuevo_pedido(negocio, telefono, s)
            return textos.texto_confirmacion(negocio, s), s
        if RESPUESTA_NO.fullmatch(t):
            return "Pedido cancelado. Escribe *hola* para empezar de nuevo.", None
        nota = " ".join(texto.split())
        if len(nota) >= 3 and n is None:  # cualquier otro texto es una nota para la cocina
            if len(nota) > MAX_NOTAS:
                return f"La nota es muy larga (máximo {MAX_NOTAS} caracteres). Escríbela más corta.", s
            if ENLACE.search(nota):
                return SIN_ENLACES, s
            s["notas"] = nota  # una nota nueva reemplaza la anterior (así se puede corregir)
            return "📝 Anoté tu nota.\n\n" + textos.texto_resumen(negocio, s), s
        return "Responde *SI* para confirmar o *NO* para cancelar.", s

    if estado == "FIN":  # el pedido ya fue creado
        return _estado_del_pedido(negocio_id, s)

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


def _leer_coordenadas(latitud, longitud):
    """"lat,lon" con 6 decimales, o None si no son coordenadas válidas."""
    try:
        lat, lon = float(latitud), float(longitud)
    except (TypeError, ValueError):
        return None
    return f"{lat:.6f},{lon:.6f}" if -90 <= lat <= 90 and -180 <= lon <= 180 else None


def recibir_ubicacion(negocio_id, telefono, latitud, longitud, direccion=None):
    """Se llama cuando el cliente manda su ubicación con el clip de WhatsApp.
    Se guarda como "lat,lon" y el dueño la recibe como link de Google Maps."""
    ubicacion = _leer_coordenadas(latitud, longitud)
    if ubicacion is None:
        return "No pude leer esa ubicación. Escribe tu dirección, por favor."
    direccion = " ".join((direccion or "").split())[:MAX_DIRECCION]
    if ENLACE.search(direccion):  # el nombre del lugar lo escribe quien lo comparte: puede traer un enlace
        direccion = ""
    negocio = config.NEGOCIOS[negocio_id]

    def procesar(s):
        if s is None:
            return "📍 ¡Gracias! Escribe *hola* para hacer tu pedido.", None
        if s["estado"] == "FIN":  # pedido ya hecho: se le pasa al dueño para que el domiciliario lo encuentre
            pedido = db.obtener_pedido(negocio_id, s["pedido_id"]) if s.get("pedido_id") else None
            if pedido is None:
                return "📍 ¡Gracias! Escribe *hola* para hacer un pedido nuevo.", s
            db.guardar_ubicacion(pedido["id"], ubicacion)
            notificaciones.ubicacion_recibida(negocio, pedido, ubicacion)
            return "📍 ¡Gracias! Le pasamos tu ubicación al negocio.", s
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
