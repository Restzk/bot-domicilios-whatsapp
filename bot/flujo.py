"""
FLUJO: la conversación. Es una máquina de estados:
MENU -> [REEMPLAZO] -> CANTIDAD -> [ADICIONES] -> (de vuelta a MENU) -> [SUGERENCIA] -> NOMBRE -> ZONA -> DIRECCION -> PAGO
    -> [EFECTIVO] -> CONFIRMAR -> FIN
Atajos y extras:
  - "repetir" (al saludar): arma el último pedido con los precios de HOY y pregunta si va a la misma dirección
    (MISMA_DIRECCION).
  - En CONFIRMAR el cliente puede escribir una nota para la cocina ("sin cebolla"), un cupón ("cupon AMIGO10")
    o programar el pedido ("programar 7:30 pm") antes de decir SI.
  - "estado" en cualquier momento: cómo va su último pedido.
  - REEMPLAZO: si el producto lleva un ingrediente agotado ("agotado carne desmechada por pollo desmechado"),
    antes de la cantidad se le cuenta el cambio y se le pregunta si lo quiere así (ver ingredientes.py).
  - CARTA (si el restaurante la tiene prendida): en vez de elegir producto por producto en el chat, el cliente
    recibe un link a la carta virtual, arma todo ahí y lo envía (ver carta.py). Sigue en NOMBRE.
    "chat" vuelve a pedir por aquí; "carta" (antes de confirmar) manda un link para cambiar el pedido.
  - Después de que el dueño marca "entregado", el cliente califica de 1 a 5 (y, si fue mala, deja un
    comentario: COMENTARIO).
En cualquier momento puede mandar su ubicación de WhatsApp (ver recibir_ubicacion).
El estado de cada cliente se guarda en la base de datos, no en memoria.
"""
import json
import re
import uuid
from datetime import datetime, timedelta, timezone

from . import config, db, fudo, horario, ingredientes, notificaciones, pagos, textos, whatsapp, zonas
from . import carta  # después de los demás: textos y pagos se importan entre sí
from .calculos import (POR_GPS, distancia_km, domicilio, extras_elegidos, items_del_carrito, leer_ubicacion,
                       leer_valor, plata, subtotal, total, usa_gps, zona_de)

MAX_TEXTO = 500       # nadie necesita más para pedir; corta mensajes gigantes
MAX_NOMBRE = 60
MAX_DIRECCION = 200
MAX_NOTAS = 200
MAX_COMENTARIO = 300
MAX_POR_PRODUCTO = 20
MAX_CAMBIO = 200_000  # "pago con" más de esto por encima del total es casi seguro un error al escribir
INTENTOS_MAX_CUPON = 5        # cupones mal escritos por cliente cada 15 minutos (contra adivinar códigos)
VENTANA_CUPON = 15 * 60
MIN_ANTICIPACION = 30         # minutos: un pedido programado tiene que ser al menos para dentro de media hora
MAX_DIAS_PROGRAMADO = 2       # y como mucho para pasado mañana
RESPUESTA_SI = re.compile(r"s|s[ií]+p?|ok|okey|dale|listo|confirmo|claro")
RESPUESTA_NO = re.compile(r"no+|n|cancelar")
# Lo que devuelve WhatsApp cuando el cliente toca una opción de una lista (ver textos.menu_cliente)
# Lo que llega al tocar un barrio ("lista:zona:12"), un grupo de letras ("lista:barrios:3") o su página siguiente
ZONA_DE_LISTA = re.compile(r"lista:(zona|barrios)(?::([0-9]{1,4}))?(?::([0-9]{1,3}))?")
OPCION_DE_LISTA = re.compile(r"lista:(producto|productos|categoria|categorias|terminar)(?::([0-9]{1,4}))?(?::([0-9]{1,4}))?")
# Toques en la lista de adiciones (ver textos.texto_adiciones). Llevan el número del producto: así un toque en una
# lista vieja (de otro producto) no marca por error una adición del producto actual
ADICION_DE_LISTA = re.compile(
    r"lista:adicion:([0-9]{1,4}):([0-9]{1,2})|lista:adiciones:([0-9]{1,4}):(listo|nada|pagina:[0-9]{1,2})")
LISTO = ("listo", "ya", "eso es todo", "nada mas", "nada más", "seguir")
# Saludos: "buenas", "buenas tardes", "hola buenas noches", "buen día, quiero pedir"... Un mensaje cuenta como saludo
# si TODAS sus palabras son de saludo (así "buenas" en una dirección no reinicia nada) y al menos una es un saludo
SALUDO_NUCLEO = re.compile(r"h?ola+s?|holi+s?|holis|buen[oa]?s*|saludos|hey|ey|al[oó]|men[uú]|carta|quiubo|pedir|ordenar")
PALABRAS_DE_SALUDO = {
    "dias", "días", "dia", "día", "tardes", "tarde", "noches", "noche", "que", "qué", "mas", "más", "hubo", "tal",
    "como", "cómo", "esta", "está", "estas", "estás", "van", "vas", "vecino", "vecina", "amigo", "amiga", "señor",
    "señora", "señorita", "senor", "senora", "quiero", "quisiera", "me", "gustaria", "gustaría", "pedir", "hacer",
    "un", "una", "pedido", "domicilio", "ver", "el", "la", "porfa", "por", "favor", "regalas", "y", "pues", "q",
}
MAX_PALABRAS_SALUDO = 8
VOLVER = ("volver", "atras", "atrás", "categorias", "categorías")
# Los botones del saludo (con la carta virtual). Solo se aceptan estos ids (ver app.procesar_mensaje)
BOTONES_TIPO = {"tipo:domicilio": 1, "tipo:recoger": 2, "tipo:asesor": 3}
PAUSA_ASESOR = timedelta(minutes=30)  # el bot no contesta en ese chat mientras alguien del local lo atiende
PEDIR_CARTA = ("carta", "ver carta", "ver la carta", "link", "enlace", "cambiar pedido", "cambiar mi pedido",
               "editar pedido")
PEDIR_POR_CHAT = ("chat", "aqui", "aquí", "por aqui", "por aquí", "pedir aqui", "pedir aquí", "pedir por aqui",
                  "pedir por aquí")
# Pedir una persona. Donde el cliente escribe texto libre, solo cuenta el mensaje exacto: "hablar con el portero"
# es una nota para el domiciliario y "Queja" podría ser parte de una dirección
PERSONA_EN_FRASE = re.compile(r"\b(asesora?|ayuda|reclamo|queja|humano|agente|hablar con)\b")
PERSONA_EXACTA = re.compile(r"(un |una )?(asesora?|ayuda|reclamo|queja|humano|agente|persona)"
                            r"|hablar con (alguien|una persona|un asesor|una asesora)")
TEXTO_LIBRE = ("NOMBRE", "DIRECCION", "CONFIRMAR", "COMENTARIO")
ESTADO = ("estado", "mi pedido", "seguimiento", "como va mi pedido", "cómo va mi pedido")
LISTA_NUMEROS = re.compile(r"[0-9]{1,2}(?:\s*(?:,|y|\s)\s*[0-9]{1,2})*")
ESTRELLAS = re.compile(r"([1-5])(?: ?(?:estrellas?|⭐+))?|(⭐{1,5})")
CUPON = re.compile(r"cup[oó]n:? *([a-z0-9-]{3,20})")
PROGRAMAR = re.compile(r"programar(?: (?:para )?(?:(hoy|mañana|manana) )?(?:a las )?([0-9]{1,2})(?:[:.]([0-9]{2}))?"
                       r" *(am|pm|a\.? ?m\.?|p\.? ?m\.?)?)?")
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
# Un número de tarjeta escrito en la nota (o en el nombre, la dirección...) le llegaría al dueño por WhatsApp y
# quedaría guardado. El bot nunca necesita la tarjeta: si un texto la trae, se rechaza.
POSIBLE_TARJETA = re.compile(r"(?:\d[ -]?){13,19}")
SIN_TARJETAS = ("🔒 Parece que escribiste un número de tarjeta. ¡No lo mandes por aquí! Nunca te pediremos datos de "
                "tu tarjeta: el pago se hace en el datáfono o en la app de tu banco. Escríbelo de nuevo sin ese número.")


def parece_tarjeta(texto):
    """True si el texto trae un número de 13 a 19 dígitos que pasa la prueba de Luhn (la que cumplen todas las
    tarjetas). Así no se confunde con un teléfono (10 dígitos) ni con una dirección."""
    for encontrado in POSIBLE_TARJETA.finditer(texto or ""):
        digitos = [int(c) for c in encontrado.group() if c.isdigit()]
        suma = 0
        for i, d in enumerate(reversed(digitos)):
            if i % 2 == 1:
                d = d * 2 - 9 if d > 4 else d * 2
            suma += d
        if 13 <= len(digitos) <= 19 and suma % 10 == 0:
            return True
    return False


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


def _resumen(negocio_id, negocio, s):
    return textos.texto_resumen(negocio, s, db.hay_cupones_activos(negocio_id))


def _elegir_producto(negocio_id, negocio, n, s):
    if n not in negocio["menu"]:
        return "Ese producto ya no está en el menú. Elige otro.\n\n" + _menu(negocio_id, negocio, s), s
    if n in db.agotados(negocio_id):
        return (f"😔 *{negocio['menu'][n]['nombre']}* está agotado por hoy. "
                "Escribe otro número, o *0* para terminar."), s
    s["producto"] = n
    cambios = ingredientes.cambios_de(negocio, n, db.ingredientes_agotados(negocio_id))
    if cambios:  # lleva algo que se acabó: se le cuenta con qué sale y se le pregunta si lo quiere así
        s["estado"] = "REEMPLAZO"
        return ingredientes.mensaje_al_cliente(negocio, n, cambios), s
    return _preguntar_cantidad(negocio, n, s)


def _preguntar_cantidad(negocio, n, s):
    s["estado"] = "CANTIDAD"
    return f"¡Buena elección! 😋 ¿Cuántas unidades de *{negocio['menu'][n]['nombre']}* quieres?", s


def _con_cambios(negocio_id, negocio):
    """Los productos que hoy salen distinto por un ingrediente agotado: no se agregan sin preguntarle al cliente
    (ni como sugerencia ni al repetir el último pedido)."""
    agotados = db.ingredientes_agotados(negocio_id)
    return {num for num in negocio["menu"] if agotados and ingredientes.cambios_de(negocio, num, agotados)}


def _agregado(negocio_id, negocio, s):
    """Respuesta después de sumar un producto al carrito: se vuelve a elegir."""
    s["estado"] = "MENU"
    if textos.usa_categorias(negocio):  # vuelve a las categorías para que siga eligiendo
        s.pop("categoria", None)
        return ("✅ ¡Agregado! ¿Te provoca algo más? Elige otra categoría, o escribe *0* si ya es todo.\n\n"
                + _menu(negocio_id, negocio, s)), s
    return _menu(negocio_id, negocio, s).con_texto(
        "✅ ¡Agregado! ¿Te provoca algo más? Escribe otro número, o *0* si ya es todo.",
        "✅ ¡Agregado! ¿Te provoca algo más? Toca *Ver menú* para sumar otra cosa o terminar tu pedido."), s


def sugerencias_del_negocio(negocio):
    """Los productos que el dueño quiere ofrecer, en orden de preferencia (ej: gaseosa, brownie, papas).
    Acepta también el formato viejo de una sola sugerencia ("sugerencia": 15)."""
    lista = negocio.get("sugerencias")
    if lista is None and negocio.get("sugerencia"):
        lista = [negocio["sugerencia"]]
    return [num for num in lista or [] if num in negocio["menu"]]


def _sugerencia(negocio_id, negocio, s):
    """Qué ofrecerle según lo que YA lleva: el primer producto de la lista del dueño cuya CATEGORÍA no esté en el
    pedido. Así, si pidió hamburguesa, papas y gaseosa, se le ofrece el postre; si solo pidió postre, la bebida.
    None si ya se le ofreció algo en esta conversación, o si ya lleva de todo (o lo sugerible está agotado)."""
    if s.get("sugerencia_ofrecida"):
        return None
    agotados = db.agotados(negocio_id) | _con_cambios(negocio_id, negocio)
    categorias_que_lleva = {negocio["menu"][num].get("categoria") for num in s["carrito"] if num in negocio["menu"]}
    for num in sugerencias_del_negocio(negocio):
        categoria = negocio["menu"][num].get("categoria")
        if num in s["carrito"] or num in agotados or (categoria and categoria in categorias_que_lleva):
            continue
        return num
    return None


def _terminar_de_elegir(negocio_id, negocio, s):
    if not s["carrito"]:
        return "Tu pedido está vacío. Elige al menos un producto.\n\n" + _menu(negocio_id, negocio, s), s
    s.pop("categoria", None)
    sugerida = _sugerencia(negocio_id, negocio, s)
    if sugerida:
        s["sugerencia_ofrecida"] = True
        s["sugerida"] = sugerida  # se recuerda cuál fue: el dueño puede cambiar la lista mientras tanto
        s["estado"] = "SUGERENCIA"
        item = negocio["menu"][sugerida]
        return (f"💡 Para completar tu pedido, ¿le agregas *{item['nombre']}* por {plata(item['precio'])}?\n\n"
                "1. Sí, agrégalo\n2. No, gracias"), s
    return _pedir_datos(negocio_id, negocio, s)


def ofrece_recoger(negocio):
    """¿El restaurante deja que el cliente recoja su pedido en el local?"""
    return bool((negocio.get("recoger") or {}).get("activo"))


def texto_tipo_de_pedido(negocio):
    recoger = negocio.get("recoger") or {}
    donde = f" ({recoger['direccion']})" if recoger.get("direccion") else ""
    return ("¿Te lo llevamos a la casa o prefieres pasar por él?\n\n"
            "1. 🛵 *Domicilio*: te lo llevamos\n"
            f"2. 🏃 *Recoger en el local*{donde}: sin costo de domicilio\n"
            "3. 👤 *Hablar con un asesor*\n\n"
            "Escribe *1*, *2* o *3*.")


def saludo_con_botones(negocio, extra=""):
    """El saludo con la carta virtual: corto, el aviso de datos en una línea y botones para tocar.
    Si Meta no acepta los botones, llega el mismo texto con las opciones numeradas."""
    cuerpo = (f"¡Hola! 👋 Te saludamos desde *{negocio['nombre']}*, un gusto atenderte.\n\n"
              f"{textos.texto_aviso_privacidad(negocio)}{extra}¿Cómo quieres tu pedido?")
    botones = [("tipo:domicilio", "🛵 Domicilio")]
    numeradas = ["1. 🛵 *Domicilio*"]
    if ofrece_recoger(negocio):
        botones.append(("tipo:recoger", "🏃 Recoger"))
        donde = (negocio.get("recoger") or {}).get("direccion")
        numeradas.append("2. 🏃 *Recoger en el local*" + (f" ({donde})" if donde else ""))
    botones.append(("tipo:asesor", "Hablar con alguien"))
    numeradas.append("3. 👤 *Hablar con alguien*")
    texto = cuerpo + "\n\n" + "\n".join(numeradas) + "\n\nEscribe el número de la opción."
    return whatsapp.ConBotones(texto, cuerpo, botones)


def _texto_zonas(negocio_id, negocio, ahora=None):
    """La lista de zonas con lo que está cerrado AHORA tachado (y la opción de recoger, si el local la tiene)."""
    return zonas.texto_zonas(negocio_id, negocio, ahora or horario.ahora_en(negocio), ofrece_recoger(negocio))


def _momento_de_entrega(negocio, s, ahora=None):
    """Para revisar si una zona está abierta: la hora del pedido programado, o ahora."""
    ahora = ahora or horario.ahora_en(negocio)
    if s.get("para"):
        return datetime.fromisoformat(s["para"]).astimezone(ahora.tzinfo)
    return ahora


def _elegir_zona(negocio_id, negocio, n, ahora, s, telefono=None):
    """El cliente eligió el barrio n (escribiendo el número o el nombre, o tocándolo en la lista)."""
    zona = negocio["zonas"][n]
    abierta, motivo = zonas.disponible(negocio_id, negocio, n, ahora)
    if not abierta:
        return f"😔 {zona['nombre']}: {motivo}.\n\n" + _texto_zonas(negocio_id, negocio, ahora), s
    if _antes_de_la_carta(s):  # todavía no elige: el mínimo se revisa en la carta
        s["zona"] = n
        nota = f"\nℹ️ {zona['nota']}" if zona.get("nota") else ""
        minimo = f" (pedido mínimo {plata(zona['minimo'])})" if zona["minimo"] else ""
        return _carta_o_menu(negocio_id, negocio, telefono, s,
                             f"✅ Entregamos en *{zona['nombre']}*: domicilio {plata(zona['costo'])}{minimo}.{nota}"), s
    sub = subtotal(negocio, s)
    if sub < zona["minimo"]:
        return (f"Para {zona['nombre']} el pedido mínimo es {plata(zona['minimo'])} y llevas {plata(sub)}.\n"
                f"Elige otra zona, o escribe *agregar* para sumar más productos."), s
    s["zona"] = n
    s["estado"] = "DIRECCION"
    nota = f"\nℹ️ {zona['nota']}" if zona.get("nota") else ""
    return (f"¡Claro! Entregamos en {zona['nombre']} 🛵 El domicilio es de {plata(zona['costo'])}.{nota}\n"
            "¿Me compartes tu dirección? (calle, número y alguna referencia)"), s


def _pedir_datos(negocio_id, negocio, s):
    """Después de elegir los productos: el nombre (o lo que sigue, si ya lo dio)."""
    if "nombre" in s:  # volvió a agregar productos, o repitió un pedido: ya tenemos su nombre
        if s.get("recoger"):  # sin domicilio no se miran los sellos, así que el teléfono no hace falta
            return _ir_a_pago(negocio_id, negocio, None, s)
        if s.get("carta_primero"):  # dijo su barrio antes de la carta y luego pidió por el chat
            return _seguir_con_la_entrega(negocio_id, negocio, None, s)
        s["estado"] = "ZONA"
        return _texto_zonas(negocio_id, negocio), s
    s["estado"] = "NOMBRE"
    return "¡Perfecto! ¿A nombre de quién va el pedido?", s


TEXTO_CARTA = ("🍕 Toca *Ver la carta*, elige todo lo que quieras y dale *Enviar pedido*. "
               "Aquí te confirmo el resto 😉\n\n¿Prefieres pedir por este chat? Escribe *chat*.")
TEXTO_CAMBIAR = ("✏️ Toca *Ver la carta* para cambiar tu pedido: ahí está lo que ya elegiste. "
                 "Cuando termines, dale *Enviar pedido*.")
TEXTO_RECORDAR_CARTA = ("👆 Para pedir, toca *Ver la carta*, elige lo que quieras y dale *Enviar pedido*.\n\n"
                        "¿Prefieres pedir por este chat? Escribe *chat*. ¿Hablar con alguien? Escribe *asesor*.")


def _antes_de_la_carta(s):
    """Con la carta virtual, el barrio se pide ANTES de elegir: el carrito todavía está vacío."""
    return bool(s.get("carta_primero")) and not s["carrito"]


def _despues_de_la_direccion(negocio_id, negocio, telefono, s):
    """Ya dio la dirección: falta el nombre (con la carta se pide al final) o ya se puede pagar."""
    if "nombre" not in s:
        s["estado"] = "NOMBRE"
        return "📝 ¿A nombre de quién va el pedido?", s
    return _ir_a_pago(negocio_id, negocio, telefono, s)


def _carta_o_menu(negocio_id, negocio, telefono, s, aviso):
    """Ya dijo cómo lo quiere (barrio o recoger): le llega la carta. Si el dueño la apagó mientras tanto, se sigue
    por el chat como siempre (un link a una carta apagada no le serviría)."""
    if carta.activa(negocio):
        return _mandar_carta(negocio_id, negocio, telefono, s, f"{aviso}\n\n{TEXTO_CARTA}")
    s.pop("carta_primero", None)
    s["estado"] = "MENU"
    return f"{aviso}\n\nMira lo que tenemos:\n\n" + _menu(negocio_id, negocio, s)


def _seguir_con_la_entrega(negocio_id, negocio, telefono, s, ahora=None):
    """A domicilio, después de elegir (o de dar el nombre): si ya dijo su barrio (p. ej. antes de la carta), no se le
    vuelve a preguntar; se revisa que siga abierto y que alcance el mínimo, y sigue la dirección."""
    zona = zona_de(negocio, s) if "zona" in s else None
    if zona:
        abierta = zonas.disponible(negocio_id, negocio, s["zona"], _momento_de_entrega(negocio, s, ahora),
                                   s.get("km"))[0]
        sub = subtotal(negocio, s)
        if abierta and sub >= zona["minimo"]:
            if s.get("direccion"):
                return _despues_de_la_direccion(negocio_id, negocio, telefono, s)
            s["estado"] = "DIRECCION"
            return f"🛵 Domicilio a {zona['nombre']}.\n📍 ¿Cuál es tu dirección? (calle, número y alguna referencia)", s
        s.pop("zona", None)
        s["estado"] = "ZONA"
        motivo = (f"Para {zona['nombre']} el pedido mínimo es {plata(zona['minimo'])} y llevas {plata(sub)}. "
                  "Escribe *agregar* para sumar más productos, o elige otra opción." if abierta
                  else f"😔 Ya no estamos entregando en {zona['nombre']}. Elige otra opción.")
        return motivo + "\n\n" + _texto_zonas(negocio_id, negocio, ahora), s
    s["estado"] = "ZONA"
    return _texto_zonas(negocio_id, negocio, ahora), s


def _mandar_carta(negocio_id, negocio, telefono, s, texto):
    """Pasa al paso CARTA (o se queda donde iba, si está cambiando un pedido) y arma el mensaje con el link."""
    if not s["carrito"] or s["estado"] in carta.ELIGIENDO:
        s["estado"] = "CARTA"
    return carta.mensaje(texto, carta.nuevo_link(negocio_id, telefono, s))


def recibir_carta(negocio_id, telefono, token_huella, pedido):
    """Llegó el pedido que el cliente armó en la carta virtual (ya revisado por carta.leer_pedido).
    Llena su carrito y sigue con lo que falta. Devuelve el mensaje para el cliente, o None si su conversación ya
    no espera ese pedido (venció, pidió otro link o ya confirmó)."""
    negocio = config.NEGOCIOS[negocio_id]

    def procesar(s):
        if not carta.puede_recibir(s, token_huella):
            return None, s
        s.update(carrito=dict(pedido["carrito"]), extras=dict(pedido["extras"]), cambios=dict(pedido["cambios"]))
        for campo in ("categoria", "producto", "sugerida", "sugerido", "paga_con"):
            s.pop(campo, None)
        s["sugerencia_ofrecida"] = True  # la carta ya le mostró todo: no se le ofrece nada más
        s["carta_usada"] = s.pop("carta")  # el link es de un solo uso: para cambiar algo se pide otro
        recibido = carta.texto_recibido(negocio, s) + "\n\n"
        zona = None if s.get("recoger") else zona_de(negocio, s)
        if not s.get("recoger") and (zona is None or subtotal(negocio, s) < zona["minimo"]):
            s.pop("zona", None)  # sin barrio (pidió por el chat antes) o ya no alcanza el mínimo: se elige ahora
            s["estado"] = "ZONA"
            return recibido + _texto_zonas(negocio_id, negocio), s
        if not s.get("recoger") and not s.get("direccion"):
            s["estado"] = "DIRECCION"
            return recibido + "📍 ¿Cuál es tu dirección? (calle, número y alguna referencia)", s
        if "nombre" not in s:
            s["estado"] = "NOMBRE"
            return recibido + "📝 ¿A nombre de quién va el pedido?", s
        respuesta, s = _ir_a_pago(negocio_id, negocio, telefono, s)  # ya tenía todo: falta el pago
        return recibido + str(respuesta), s

    return _con_sesion(negocio_id, telefono, procesar)


def _ir_a_pago(negocio_id, negocio, telefono, s):
    """Pasa a elegir el pago. Aquí se revisa si el cliente completó sus sellos (domicilio gratis): así el total
    que ve al elegir efectivo ya trae el descuento. Los sellos se gastan de verdad al confirmar (db.crear_pedido).
    Si recoge en el local no hay domicilio que regalar: los sellos se guardan para un pedido a domicilio."""
    meta = negocio.get("sellos_meta") or 0
    if meta and not s.get("recoger") and db.sellos(negocio_id, telefono) >= meta:
        s["premio_sellos"] = meta
    else:
        s.pop("premio_sellos", None)
    s["estado"] = "PAGO"
    premio = "🎁 ¡Completaste tus sellos! Este domicilio te sale *GRATIS*.\n\n" if s.get("premio_sellos") else ""
    return premio + textos.texto_pagos(negocio), s


def _opcion_de_lista(negocio_id, negocio, elegida, estado, s):
    """El cliente tocó una opción de una lista. Puede ser una lista vieja del chat: por eso solo sirve mientras
    está eligiendo productos (si no, "Pizza" podría quedar guardado como su nombre o su dirección)."""
    if estado not in ("MENU", "REEMPLAZO", "CANTIDAD", "ADICIONES"):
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


def es_saludo(t):
    """True si el mensaje es solo un saludo o un "quiero pedir": "buenas tardes", "hola, buenas noches",
    "buen día vecino, quiero hacer un pedido". t ya viene en minúsculas y sin signos al principio y al final."""
    if re.search(r"[0-9]", t):  # "buenas, calle 10 #5-20" es una dirección
        return False
    palabras = re.findall(r"[a-záéíóúñü]+", t)
    if not palabras or len(palabras) > MAX_PALABRAS_SALUDO:
        return False
    if any(not SALUDO_NUCLEO.fullmatch(p) and p not in PALABRAS_DE_SALUDO for p in palabras):
        return False
    return any(SALUDO_NUCLEO.fullmatch(p) for p in palabras)


def _adiciones_marcadas(negocio, s, num):
    """Los índices de adiciones que el cliente tiene marcados para el producto num, solo los que existen hoy."""
    cuantas = len(negocio["menu"][num].get("adiciones") or [])
    return sorted({i for i in (s.get("extras") or {}).get(str(num)) or [] if isinstance(i, int) and 0 <= i < cuantas})


def _tocar_adicion(negocio_id, negocio, toque, estado, s):
    """El cliente tocó una opción de la lista de adiciones: marca o desmarca una adición, "Listo" o "Sin adiciones".
    Solo cuenta si está eligiendo adiciones de ESE producto: un toque en una lista vieja no cambia nada."""
    num = s.get("producto")
    producto = int(toque.group(1) or toque.group(3))
    if estado != "ADICIONES" or producto != num or num not in negocio["menu"]:
        return "Esa lista ya pasó 🙂 Responde a la última pregunta, o escribe *hola* para empezar de nuevo.", s
    if toque.group(4) == "nada":
        s.setdefault("extras", {}).pop(str(num), None)
        return _agregado(negocio_id, negocio, s)
    if toque.group(4) == "listo":
        return _agregado(negocio_id, negocio, s)
    if toque.group(4):  # "Ver más": la otra página de la lista, sin cambiar lo marcado
        pagina = int(toque.group(4).split(":")[1])
        return textos.texto_adiciones(negocio, num, s["carrito"].get(num, 1), _adiciones_marcadas(negocio, s, num),
                                      pagina), s

    adiciones = negocio["menu"][num].get("adiciones") or []
    i = int(toque.group(2)) - 1
    marcadas = set(_adiciones_marcadas(negocio, s, num))
    if not 0 <= i < len(adiciones):  # el dueño la borró mientras el cliente elegía
        aviso = "Esa opción ya no está 😅"
    elif i in marcadas:
        marcadas.discard(i)
        aviso = f"➖ Quité *{adiciones[i]['nombre']}*."
    else:
        marcadas.add(i)
        aviso = f"✅ Agregué *{adiciones[i]['nombre']}*."
    if marcadas:
        s.setdefault("extras", {})[str(num)] = sorted(marcadas)
    else:
        s.setdefault("extras", {}).pop(str(num), None)
    # Se vuelve a mostrar la página donde está lo que tocó (con 11 adiciones, la 9 está en la segunda)
    pagina = i // (whatsapp.MAX_FILAS - 2) + 1 if 0 <= i < len(adiciones) else 1
    return aviso + "\n\n" + textos.texto_adiciones(negocio, num, s["carrito"].get(num, 1), marcadas, pagina), s


def _crear_pedido(negocio_id, negocio, telefono, s):
    """Guarda el pedido en la base de datos. Devuelve (pedido_id, referencia, nuevo).
    Puede lanzar db.BeneficioNoDisponible si el cupón o los sellos ya no se pueden usar."""
    referencia = f"{negocio_id}-{uuid.uuid4().hex[:10]}" if s["pago"] == "link" else None
    estado = "CONTRA_ENTREGA" if s["pago"] in config.AL_RECIBIR else "PENDIENTE"
    sin_descuento = subtotal(negocio, s) + domicilio(negocio, s)
    if s.get("recoger"):
        zona, direccion = textos.RECOGE, (negocio.get("recoger") or {}).get("direccion") or "En el local"
    else:
        zona, direccion = zona_de(negocio, s)["nombre"], s["direccion"]
    return db.crear_pedido(negocio_id, telefono, s["nombre"], direccion, zona, items_del_carrito(negocio, s),
                           total(negocio, s), s["pago"], estado, referencia,
                           s.get("notas"), s.get("ubicacion"), s.get("sesion"),
                           descuento=sin_descuento - total(negocio, s),
                           cupon=(s.get("cupon") or {}).get("codigo"),
                           premio_sellos=s.get("premio_sellos") or 0, para=s.get("para"),
                           recoger=s.get("recoger", False), km=s.get("km"))


def _quitar_agotados(negocio_id, negocio, s):
    """Si algo del carrito se agotó mientras el cliente pedía, lo quita. Devuelve los nombres quitados.
    También quita lo que ahora saldría distinto (se acabó un ingrediente) si el cliente no aceptó ese cambio:
    nunca le llega algo diferente a lo que pidió sin que lo sepa."""
    agotados = db.agotados(negocio_id)
    con_cambios = _con_cambios(negocio_id, negocio)
    aceptados = s.get("cambios") or {}
    quitados = [num for num in s["carrito"]
                if num in agotados or (num in con_cambios and str(num) not in aceptados)]
    for num in quitados:
        del s["carrito"][num]
        (s.get("extras") or {}).pop(str(num), None)
        (s.get("cambios") or {}).pop(str(num), None)
    return [negocio["menu"][num]["nombre"] for num in quitados]


def _estado_del_pedido(negocio_id, s):
    """Respuesta cuando el cliente escribe después de hacer su pedido: siempre según lo que dice la
    base de datos (el dueño pudo confirmar, despachar o cancelar, o Wompi pudo aprobar o rechazar)."""
    pedido = db.obtener_pedido(negocio_id, s["pedido_id"]) if s.get("pedido_id") else None
    if pedido is None:
        return "Escribe *hola* para hacer un nuevo pedido.", None
    respuesta, sigue = texto_estado(pedido)
    return respuesta, (s if sigue else None)


def texto_estado(pedido):
    """(texto, sigue_la_conversación) con el estado de un pedido y su línea de tiempo."""
    linea = f"\n\n📦 *Pedido #{pedido['id']}*\n{textos.linea_de_tiempo(pedido)}"
    if pedido["entrega"] == "CANCELADO":
        return (f"Tu pedido #{pedido['id']} fue cancelado por el restaurante. "
                "Escribe *hola* para hacer otro pedido."), False
    if pedido["entrega"] == "ENTREGADO":
        return "✅ Tu pedido ya fue entregado. ¡Gracias por pedirnos! Escribe *hola* para hacer otro." + linea, False
    if pedido["entrega"] == "EN_CAMINO" and pedido["recoger"]:
        return "✅ Tu pedido ya está listo: pasa a recogerlo cuando quieras." + linea, True
    if pedido["entrega"] == "EN_CAMINO":
        return "🛵 Tu pedido va en camino. Escribe *hola* para hacer un pedido nuevo." + linea, True
    estado = pedido["estado_pago"]
    if estado in db.VENDIDO:
        confirmado = "✅ Tu pago ya está confirmado y tu" if estado == "APROBADO" else "👨‍🍳 Tu"
        return f"{confirmado} pedido está en preparación. Te avisamos cuando salga." + linea, True
    if estado == "REVISAR":
        return "Estamos revisando tu pago. El negocio se comunicará contigo en breve.", True
    if estado == "PENDIENTE" and pedido["metodo_pago"] == "transferencia":
        return ("Tu pedido está en espera de pago. Cuando pagues, envía la captura del "
                "comprobante por este chat (como imagen). Escribe *hola* para un pedido nuevo."), True
    if estado == "PENDIENTE":
        return ("Seguimos esperando la confirmación de tu pago. Apenas llegue te avisamos por aquí. "
                "Si ya pagaste, puede tardar un par de minutos."), True
    return "Tu pago no se completó. Escribe *hola* para hacer el pedido de nuevo.", False  # EXPIRADO o RECHAZADO


def _ajustar_a_cambios_del_menu(negocio_id, negocio, s):
    """El dueño puede borrar productos o zonas desde el panel mientras alguien está pidiendo.
    Se quita del carrito lo que ya no existe y, si hace falta, se devuelve al cliente al paso que corresponde.
    Devuelve el mensaje para el cliente, o None si no cambió nada que le afecte."""
    if s["estado"] in ("FIN", "BORRAR_DATOS", "COMENTARIO", "TIPO"):
        return None
    if s.get("recoger") and not ofrece_recoger(negocio):  # el dueño apagó "recoger" mientras el cliente pedía
        s.pop("recoger")
        if s["estado"] in ("PAGO", "EFECTIVO", "CONFIRMAR"):
            s["estado"] = "ZONA"
            return ("El restaurante ya no tiene pedidos para recoger en este momento, así que te lo llevamos 🛵\n\n"
                    + _texto_zonas(negocio_id, negocio))
    s["carrito"] = {num: cant for num, cant in s["carrito"].items() if num in negocio["menu"]}
    # Se guardan los del carrito y el del producto que está eligiendo (aceptó el cambio y aún no dice cuántas)
    vigentes = set(s["carrito"]) | {s.get("producto")}
    for campo in ("extras", "cambios"):
        if s.get(campo):
            s[campo] = {k: v for k, v in s[campo].items() if k.isdigit() and int(k) in vigentes}
    if s.get("categoria") not in textos.categorias(negocio) or not textos.usa_categorias(negocio):
        s.pop("categoria", None)
    if not s["carrito"] and s["estado"] not in ("CARTA", "MENU", "REEMPLAZO", "CANTIDAD", "ASESOR") \
            and not _antes_de_la_carta(s):
        s["estado"] = "MENU"
        return "El menú cambió y tu pedido quedó vacío 😅 Elige de nuevo.\n\n" + _menu(negocio_id, negocio, s)
    if s["estado"] in ("REEMPLAZO", "CANTIDAD", "ADICIONES") and s["producto"] not in negocio["menu"]:
        s["estado"] = "MENU"
        return "Ese producto ya no está en el menú. Elige otro.\n\n" + _menu(negocio_id, negocio, s)
    if "zona" in s and zona_de(negocio, s) is None:  # borró el barrio, o cambió los precios por km
        del s["zona"]
        if s["estado"] in ("DIRECCION", "PAGO", "EFECTIVO", "CONFIRMAR", "MISMA_DIRECCION"):
            s["estado"] = "ZONA"
            return "Las zonas de entrega cambiaron. Elige de nuevo la tuya.\n\n" + _texto_zonas(negocio_id, negocio)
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
    if carta.activa(negocio) and (s is None or (s["estado"] in ("TIPO", "CARTA", "ZONA", "ASESOR") and not s["carrito"])):
        # Todavía no pedía nada: el bot se calla en este chat un rato para no responderle encima a la persona
        pausa = {**(s or nueva_sesion()), "estado": "ASESOR", "asesor_hasta": (ahora + PAUSA_ASESOR).isoformat()}
        minutos = int(PAUSA_ASESOR.total_seconds() // 60)
        return (textos.texto_persona(negocio, horario.esta_abierto(negocio, ahora), False)
                + f"\n\n🤖 El bot queda en silencio en este chat por {minutos} minutos. "
                  "Si quieres pedir con el bot antes, escribe *hola*."), pausa
    return textos.texto_persona(negocio, horario.esta_abierto(negocio, ahora), pidiendo), s


# ---------------------------------------------------------------- "repetir" (lo de siempre)
def _armar_repeticion(negocio_id, negocio, telefono):
    """El último pedido vendido del cliente, armado con el menú de HOY: {carrito, extras, nombre, zona, direccion}.
    Los precios nunca se copian del pedido viejo (se calculan con el menú actual), y lo que ya no existe o está
    agotado se deja por fuera. None si no hay nada que repetir."""
    pedido = db.ultimo_pedido_vendido(negocio_id, telefono)
    if pedido is None or pedido["telefono"].startswith("borrado-"):
        return None
    agotados = db.agotados(negocio_id) | _con_cambios(negocio_id, negocio)
    por_nombre = {item["nombre"]: num for num, item in negocio["menu"].items()}
    carrito, extras = {}, {}
    for it in json.loads(pedido["items"]):
        num = it.get("num")
        if num not in negocio["menu"] or negocio["menu"][num]["nombre"] != it["nombre"]:
            num = por_nombre.get(it["nombre"])  # pedidos viejos (sin número) o productos que cambiaron de número
        if num is None or num in agotados:
            continue
        carrito[num] = min(carrito.get(num, 0) + int(it["cantidad"]), MAX_POR_PRODUCTO)
        adiciones = [a["nombre"] for a in negocio["menu"][num].get("adiciones") or []]
        nombres = [e["nombre"].removesuffix(" (incluido)") for e in it.get("extras") or []]
        indices = [adiciones.index(nombre) for nombre in nombres if nombre in adiciones]
        if indices:
            extras[str(num)] = indices
    if not carrito:
        return None
    zona = next((n for n, z in negocio["zonas"].items() if z["nombre"] == pedido["zona"]), None)
    km = None
    local, cliente = leer_ubicacion(negocio.get("ubicacion_local")), leer_ubicacion(pedido["ubicacion"])
    if zona is None and usa_gps(negocio) and local and cliente:  # la vez pasada se cobró por distancia
        zona, km = POR_GPS, distancia_km(local, cliente)
    return {"carrito": carrito, "extras": extras, "nombre": pedido["nombre"], "zona": zona, "km": km,
            "ubicacion": pedido["ubicacion"],
            "direccion": pedido["direccion"], "recoger": bool(pedido["recoger"])}


def _texto_carrito(negocio, s):
    return "\n".join(f"• {cant} x {textos.nombre_con_extras(negocio['menu'][num]['nombre'], extras_elegidos(negocio, s, num))}"
                     for num, cant in s["carrito"].items())


def _repetir(negocio_id, negocio, telefono, s):
    plan = _armar_repeticion(negocio_id, negocio, telefono)
    if plan is None:
        return "No encontré un pedido anterior tuyo para repetir 🙂 Elige del menú.\n\n" + _menu(negocio_id, negocio, s), s
    if s["estado"] == "TIPO":  # todavía no eligió: igual que la última vez (si el local sigue dejando recoger)
        s["recoger"] = plan["recoger"] and ofrece_recoger(negocio)
    s.update(carrito=plan["carrito"], extras=plan["extras"], nombre=plan["nombre"])
    s.pop("categoria", None)
    texto = f"🔁 ¡Listo! Tu pedido de siempre:\n{_texto_carrito(negocio, s)}\n\n"
    if s.get("recoger"):
        respuesta, s = _ir_a_pago(negocio_id, negocio, telefono, s)
        return texto + "🏃 Lo recoges en el local.\n\n" + respuesta, s
    zona = zona_de(negocio, plan) if plan["zona"] else None
    abierta = zona and zonas.disponible(negocio_id, negocio, plan["zona"], horario.ahora_en(negocio), plan["km"])[0]
    if zona and abierta and plan["direccion"] and subtotal(negocio, s) >= zona["minimo"]:
        s["zona"], s["direccion"] = plan["zona"], plan["direccion"]
        if plan["zona"] == POR_GPS:
            s["km"], s["ubicacion"] = plan["km"], plan["ubicacion"]
        s["estado"] = "MISMA_DIRECCION"
        return (texto + f"¿Lo enviamos a la misma dirección?\n📍 {zona['nombre']}, {plan['direccion']}\n\n"
                "1. Sí, a esa dirección\n2. Otra dirección"), s
    s["estado"] = "ZONA"
    return texto + _texto_zonas(negocio_id, negocio), s


# ---------------------------------------------------------------- calificación
def _calificar(negocio_id, negocio, telefono, estrellas):
    """El cliente respondió con estrellas después de recibir su pedido. Devuelve (respuesta, sesión) o None si
    no tenía una calificación pendiente (y entonces el número se trata como un mensaje normal)."""
    pendiente = db.calificacion_pendiente(negocio_id, telefono)
    if pendiente is None or not db.calificar(negocio_id, pendiente["pedido_id"], telefono, estrellas):
        return None
    if estrellas >= 4:
        resenas = negocio.get("enlace_resenas")
        extra = (f"\n\n⭐ ¿Nos ayudas con una reseña en Google? Toma 1 minuto:\n{resenas}" if resenas else "")
        return f"🙌 ¡Gracias por tus {estrellas} estrellas! Nos alegra que te haya gustado.{extra}", None
    notificaciones.calificacion_baja(negocio, pendiente["pedido_id"], estrellas)
    sesion = {**nueva_sesion(), "estado": "COMENTARIO", "calificado": pendiente["pedido_id"]}
    return ("😔 Lamentamos que no haya sido una buena experiencia. ¿Qué podemos mejorar? "
            "Escríbenos tu comentario (lo lee directamente el restaurante), o *no* para omitirlo."), sesion


# ---------------------------------------------------------------- pedidos programados
def _leer_programacion(negocio, m, ahora):
    """Convierte "programar 7:30 pm" en (fecha_utc_iso, None) o (None, mensaje de error)."""
    dia, hora, minuto, ampm = m.groups()
    if hora is None:
        return None, ("⏰ Escribe *programar* y la hora en que lo quieres, por ejemplo: "
                      "_programar 7:30 pm_ o _programar mañana 12:30_.")
    hora, minuto = int(hora), int(minuto or 0)
    if ampm:
        if not 1 <= hora <= 12:
            return None, "No entendí la hora 😅 Escríbela así: _programar 7:30 pm_."
        hora = hora % 12 + (12 if ampm.startswith("p") else 0)
    if hora > 23 or minuto > 59:
        return None, "No entendí la hora 😅 Escríbela así: _programar 19:30_ o _programar 7:30 pm_."
    momento = ahora.replace(hour=hora, minute=minuto, second=0, microsecond=0)
    if dia in ("mañana", "manana"):
        momento += timedelta(days=1)
    elif dia is None and momento < ahora:
        momento += timedelta(days=1)  # "programar 11 am" a las 9 pm = mañana a las 11
    if momento < ahora + timedelta(minutes=MIN_ANTICIPACION):
        return None, (f"Para programar, la hora debe ser al menos {MIN_ANTICIPACION} minutos después de ahora. "
                      "Si lo quieres ya, responde *SI*.")
    if momento > ahora + timedelta(days=MAX_DIAS_PROGRAMADO):
        return None, f"Solo podemos programar pedidos hasta {MAX_DIAS_PROGRAMADO} días antes."
    if not horario.esta_abierto(negocio, momento):
        return None, f"A esa hora estamos cerrados 😴\n\n*Horario de atención*\n{horario.texto_horario(negocio)}"
    return momento.astimezone(timezone.utc).isoformat(timespec="seconds"), None


def _programacion_vigente(negocio, s, ahora):
    """Al confirmar, la hora programada tiene que seguir siendo válida (pudo pasar tiempo o cambiar el horario)."""
    momento = datetime.fromisoformat(s["para"]).astimezone(ahora.tzinfo)
    return momento >= ahora + timedelta(minutes=15) and horario.esta_abierto(negocio, momento)


# ---------------------------------------------------------------- cupones
def _aplicar_cupon(negocio_id, negocio, telefono, codigo, s):
    intentos = f"cupon:{negocio_id}:{db.cliente_huella(negocio_id, telefono)}"
    if db.intentos_fallidos(intentos, VENTANA_CUPON) >= INTENTOS_MAX_CUPON:
        return "🔒 Demasiados cupones equivocados. Espera 15 minutos e inténtalo de nuevo.", s
    cupon, motivo = db.revisar_cupon(negocio_id, codigo.upper(), telefono)
    if cupon is None:
        db.registrar_intento_fallido(intentos)
        return {"no_existe": "Ese cupón no existe 😕 Revisa que esté bien escrito.",
                "vencido": "Ese cupón ya venció 😕",
                "agotado": "Ese cupón ya se agotó 😕",
                "usado": "Ya usaste ese cupón antes 🙂 Cada cupón es una vez por cliente."}[motivo], s
    antes = total(negocio, s)
    s["cupon"] = {"codigo": cupon["codigo"], "tipo": cupon["tipo"], "valor": cupon["valor"]}
    if s.get("paga_con") == antes:  # había dicho "exacto": sigue siendo exacto con el descuento
        s["paga_con"] = total(negocio, s)
    return "🎟️ ¡Cupón aplicado!\n\n" + _resumen(negocio_id, negocio, s), s


# ---------------------------------------------------------------- la conversación
def _procesar(negocio_id, negocio, telefono, texto, ahora, s):
    """Aplica un mensaje a la conversación. Devuelve (respuesta, sesión).
    Si la sesión devuelta es None, la conversación se borra."""
    t = texto.strip().lower().strip("!¡?¿.,;: ")  # "Hola!" y "si." cuentan igual que "hola" y "si"
    t = " ".join(t.split())
    # El número que escribió el cliente, o None. Solo dígitos 0-9: isdigit() acepta "²" y int() revienta
    n = int(t) if re.fullmatch(r"[0-9]{1,4}", t) else None
    if t in BOTONES_TIPO:  # tocó un botón del saludo
        if s is not None and s["estado"] == "TIPO":
            n = BOTONES_TIPO[t]
            t = str(n)
        elif s is not None and s["estado"] != "ASESOR":
            return "Esa opción ya pasó 🙂 Responde a la última pregunta, o escribe *hola* para empezar de nuevo.", s
        else:
            t = "hola"  # su conversación ya venció (o estaba con un asesor): empieza de nuevo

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

    # Pidió hablar con alguien: el bot no contesta en su chat por un rato (o hasta que escriba "hola")
    if s is not None and s["estado"] == "ASESOR":
        hasta = datetime.fromisoformat(s["asesor_hasta"]) if s.get("asesor_hasta") else ahora
        if ahora < hasta and t not in config.SALUDOS:
            return None, s
        s = None  # se acabó la pausa: empieza de nuevo

    # Cómo va mi pedido: siempre el pedido de ESTE teléfono (nadie puede consultar el de otra persona)
    if t in ESTADO and (s is None or s["estado"] != "COMENTARIO"):
        pedido = db.pedido_reciente(negocio_id, telefono)
        if pedido is None:
            return "No tienes pedidos de las últimas 24 horas. Escribe *hola* para hacer uno.", s
        return texto_estado(pedido)[0], s

    # Calificación (1 a 5) después de recibir el pedido: solo si no está a mitad de otro pedido
    estrellas = ESTRELLAS.fullmatch(t)
    if estrellas and (s is None or s["estado"] == "FIN"):
        valor = int(estrellas.group(1)) if estrellas.group(1) else len(estrellas.group(2))
        calificado = _calificar(negocio_id, negocio, telefono, valor)
        if calificado:
            return calificado

    # "carta": un link nuevo para elegir (o cambiar lo que ya eligió, si todavía no confirma)
    if t in PEDIR_CARTA and s is not None and s["estado"] == "ZONA" and _antes_de_la_carta(s):
        return "📍 Primero dime dónde estás y enseguida te mando la carta.\n\n" + _texto_zonas(negocio_id, negocio, ahora), s
    if (t in PEDIR_CARTA and s is not None and carta.activa(negocio)
            and s["estado"] in carta.ELIGIENDO + carta.EDITABLES and (s["carrito"] or s["estado"] == "CARTA")):
        texto_carta = TEXTO_CAMBIAR if s["carrito"] else TEXTO_CARTA
        return _mandar_carta(negocio_id, negocio, telefono, s, texto_carta), s

    # "Buenas tardes" y compañía funcionan como "hola". Pero si ya está armando un pedido, no se lo borramos por
    # saludar: se le recuerda dónde va ("hola" sí empieza de nuevo, como siempre)
    saludo = t not in config.SALUDOS and es_saludo(t)
    if saludo and s is not None and s["estado"] != "FIN":
        if s.get("carrito"):
            return ("¡Hola! 👋 Ya estás armando un pedido 🛒 Responde a la última pregunta para seguir, "
                    "o escribe *hola* si quieres empezar de nuevo."), s
        if s["estado"] in TEXTO_LIBRE:  # p. ej. un comentario después de calificar: es texto, no un saludo
            saludo = False

    # Inicio (o reinicio) de conversación: aquí se revisa el horario
    if s is None or t in config.SALUDOS or saludo or (s["estado"] == "FIN" and t.startswith("programar")):
        programar = t.startswith("programar")
        abierto = horario.esta_abierto(negocio, ahora)
        if not abierto and not (programar and negocio["horario"]):
            return (horario.mensaje_cerrado(negocio)
                    + "\n\n⏰ O escribe *programar* y deja tu pedido listo para cuando abramos."), None
        if db.esta_pausado(negocio_id):  # el dueño escribió "pausa"
            return (f"Hola 👋 Gracias por escribir a {negocio['nombre']}. En este momento no estamos recibiendo "
                    f"pedidos por alta demanda 🙏 Intenta de nuevo en un rato."), None
        nueva = nueva_sesion()
        extra = ""
        if not abierto:
            nueva["solo_programado"] = True
            extra = "⏰ Ahora estamos cerrados: elige tu pedido y al final te pido la hora para programarlo.\n\n"
        repeticion = _armar_repeticion(negocio_id, negocio, telefono)
        if repeticion:
            extra += ("🔁 Escribe *repetir* para pedir lo mismo de la última vez:\n"
                      + _texto_carrito(negocio, {**nueva, **repeticion}) + "\n\n")
        # El aviso de tratamiento de datos (Ley 1581) va al inicio de cada conversación
        bienvenida = (f"¡Hola! 👋 Bienvenido a *{negocio['nombre']}*, qué gusto que nos escribas.\n\n"
                      f"{textos.texto_aviso_privacidad(negocio)}"
                      "👤 Si en algún momento prefieres que te atienda alguien del equipo, escribe *asesor*.\n\n"
                      + extra)
        if carta.activa(negocio):  # con carta virtual: saludo corto con botones
            nueva["estado"] = "TIPO"
            saludo = saludo_con_botones(negocio, extra)
        elif ofrece_recoger(negocio):  # primero: ¿domicilio o recoger? (o hablar con un asesor)
            nueva["estado"] = "TIPO"
            saludo = bienvenida + texto_tipo_de_pedido(negocio)
        else:
            saludo = bienvenida + _menu(negocio_id, negocio)
        # El sticker de bienvenida (si el restaurante puso uno) sale antes del saludo
        return whatsapp.con_sticker(saludo, negocio.get("sticker")), nueva

    cambio = _ajustar_a_cambios_del_menu(negocio_id, negocio, s)
    if cambio:
        return cambio, s
    estado = s["estado"]

    toque = ADICION_DE_LISTA.fullmatch(t)
    if toque:
        return _tocar_adicion(negocio_id, negocio, toque, estado, s)
    elegida = OPCION_DE_LISTA.fullmatch(t)
    if elegida:
        return _opcion_de_lista(negocio_id, negocio, elegida, estado, s)
    if estado != "ZONA" and ZONA_DE_LISTA.fullmatch(t):  # una lista de barrios vieja del chat
        return "Esa lista ya pasó 🙂 Responde a la última pregunta, o escribe *hola* para empezar de nuevo.", s

    if estado == "TIPO":
        if t in ("repetir", "lo de siempre", "lo mismo"):
            return _repetir(negocio_id, negocio, telefono, s)
        quiere_recoger = n == 2 or t in ("recoger", "recogerlo", "recoger en el local", "paso por el", "paso por él")
        if quiere_recoger and not ofrece_recoger(negocio):
            return "😔 Por ahora no tenemos pedidos para recoger en el local.\n\n" + saludo_con_botones(negocio), s
        if quiere_recoger:
            s["recoger"] = True
            if carta.activa(negocio):
                return _mandar_carta(negocio_id, negocio, telefono, s,
                                     "🏃 ¡Listo! Lo recoges en el local, sin costo de domicilio.\n\n" + TEXTO_CARTA), s
            s["estado"] = "MENU"
            return "🏃 ¡Listo! Lo recoges en el local, sin costo de domicilio.\n\n" + _menu(negocio_id, negocio, s), s
        if n == 1 or t in ("domicilio", "a domicilio"):
            if carta.activa(negocio):  # primero el barrio: así la carta ya muestra el domicilio y el total
                s["carta_primero"] = True
                s["estado"] = "ZONA"
                return ("🛵 ¡Listo, te lo llevamos! Primero dime dónde estás, para calcular el domicilio.\n\n"
                        + _texto_zonas(negocio_id, negocio, ahora)), s
            s["estado"] = "MENU"
            return "🛵 ¡Listo, te lo llevamos! Mira lo que tenemos:\n\n" + _menu(negocio_id, negocio, s), s
        if n == 3:  # hablar con un asesor (escribir "asesor" también funciona en cualquier momento)
            return _pedir_persona(negocio_id, negocio, telefono, ahora, s)
        if carta.activa(negocio):
            return "Toca una de las opciones 👇\n\n" + saludo_con_botones(negocio), s
        return ("Escribe *1* para domicilio, *2* para recoger en el local o *3* para hablar con un asesor.\n\n"
                + texto_tipo_de_pedido(negocio)), s

    if estado == "CARTA":
        if t in ("repetir", "lo de siempre", "lo mismo"):
            return _repetir(negocio_id, negocio, telefono, s)
        if t in PEDIR_POR_CHAT or not carta.activa(negocio):  # prefiere tocar opciones aquí (o el dueño la apagó)
            s["estado"] = "MENU"
            s.pop("carta", None)
            return "Listo, pidamos por aquí 🙂\n\n" + _menu(negocio_id, negocio, s), s
        return _mandar_carta(negocio_id, negocio, telefono, s, TEXTO_RECORDAR_CARTA), s

    if estado == "MENU":
        if t in ("repetir", "lo de siempre", "lo mismo"):
            return _repetir(negocio_id, negocio, telefono, s)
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
                return ("Uy, No entendí 😅 Escríbeme el número de una categoría, o *0* si ya terminaste.\n\n"
                        + _menu(negocio_id, negocio, s)), s
        if n in negocio["menu"]:
            categoria = s.get("categoria")
            # Viendo una categoría, solo valen sus productos: con pizzas por tamaño, escribir "1" mirando las
            # medianas no debe agregar la pizza 1 de otra categoría (otro tamaño y otro precio)
            if categoria and n not in textos.categorias(negocio).get(categoria, []):
                return (f"😅 El {n} no está en *{categoria}*. Escribe un número de esta lista, o *volver* para ver "
                        "las categorías.\n\n" + _menu(negocio_id, negocio, s)), s
            return _elegir_producto(negocio_id, negocio, n, s)
        return ("Uy, No entendí 😅 Escríbeme el número de un producto, o *0* si ya terminaste.\n\n"
                + _menu(negocio_id, negocio, s)), s

    if estado == "REEMPLAZO":
        num = s["producto"]
        if n == 1 or RESPUESTA_SI.fullmatch(t) or t in ("si asi", "sí así", "si así", "así está bien", "asi esta bien"):
            # Se vuelve a mirar AHORA: el dueño pudo marcarlo disponible (o cambiar el reemplazo) mientras tanto
            cambios = ingredientes.cambios_de(negocio, num, db.ingredientes_agotados(negocio_id))
            if cambios:
                s.setdefault("cambios", {})[str(num)] = ingredientes.descripcion_del_cambio(cambios)
            return _preguntar_cantidad(negocio, num, s)
        if n == 2 or RESPUESTA_NO.fullmatch(t) or t in ("no gracias", "no, gracias"):
            s["estado"] = "MENU"
            return ("Listo, no te preocupes 🙂 Elige otro producto, o escribe *0* si ya es todo.\n\n"
                    + _menu(negocio_id, negocio, s)), s
        return "Responde *1* si lo quieres así, o *2* para elegir otro producto.", s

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
            if negocio["menu"][num].get("adiciones"):  # este producto tiene adiciones u opciones
                s["estado"] = "ADICIONES"
                return textos.texto_adiciones(negocio, num, s["carrito"][num], _adiciones_marcadas(negocio, s, num)), s
            return _agregado(negocio_id, negocio, s)
        return f"Dime una cantidad válida (máximo {MAX_POR_PRODUCTO - ya_lleva}).", s

    if estado == "ADICIONES":
        num = s["producto"]
        adiciones = negocio["menu"][num].get("adiciones") or []
        if n == 0 or t in ("no", "nada", "ninguna", "sin nada"):
            s.setdefault("extras", {}).pop(str(num), None)
            return _agregado(negocio_id, negocio, s)
        if t in LISTO:  # ya tocó las que quería en la lista
            return _agregado(negocio_id, negocio, s)
        if LISTA_NUMEROS.fullmatch(t):
            elegidos = sorted({int(x) for x in re.findall(r"[0-9]+", t)})
            # Solo números que existen en la lista: nada de 0, negativos ni "99" para inventar precios
            if all(1 <= x <= len(adiciones) for x in elegidos):
                s.setdefault("extras", {})[str(num)] = [x - 1 for x in elegidos]
                return _agregado(negocio_id, negocio, s)
        return ("Esa opción no está 😅 Toca *Ver opciones*, o escribe números del 1 al "
                f"{len(adiciones)} separados por coma (o *0* si no quieres nada).\n\n"
                + textos.texto_adiciones(negocio, num, s["carrito"].get(num, 1), _adiciones_marcadas(negocio, s, num))), s

    if estado == "SUGERENCIA":
        num = s.get("sugerida")
        if n == 1 or RESPUESTA_SI.fullmatch(t):
            if num in negocio["menu"] and num not in db.agotados(negocio_id):
                s["carrito"][num] = s["carrito"].get(num, 0) + 1
                s["sugerido"] = num
                respuesta, s = _pedir_datos(negocio_id, negocio, s)
                return "✅ ¡Agregado!\n\n" + str(respuesta), s
            return _pedir_datos(negocio_id, negocio, s)
        if n == 2 or RESPUESTA_NO.fullmatch(t) or t in ("no gracias", "no, gracias"):
            return _pedir_datos(negocio_id, negocio, s)
        return "Responde *1* para agregarlo o *2* para seguir sin él.", s

    if estado == "NOMBRE":
        nombre = " ".join(texto.split())  # sin saltos de línea ni espacios repetidos
        if len(nombre) < 2:
            return "Escribe tu nombre, por favor.", s
        if parece_tarjeta(nombre):
            return SIN_TARJETAS, s
        if ENLACE.search(nombre):
            return SIN_ENLACES, s
        if len(nombre) > MAX_NOMBRE:
            return f"El nombre es muy largo (máximo {MAX_NOMBRE} letras).", s
        s["nombre"] = nombre.title()
        if s.get("recoger") or (s.get("direccion") and zona_de(negocio, s)):  # ya tiene todo: falta el pago
            respuesta, s = _ir_a_pago(negocio_id, negocio, telefono, s)
            return f"¡Mucho gusto, {s['nombre']}! 😊\n\n" + respuesta, s
        if s.get("carta_primero"):  # ya dijo su barrio antes de la carta: no se le vuelve a preguntar
            respuesta, s = _seguir_con_la_entrega(negocio_id, negocio, telefono, s, ahora)
            return f"¡Mucho gusto, {s['nombre']}! 😊\n\n" + str(respuesta), s
        s["estado"] = "ZONA"
        return f"¡Mucho gusto, {s['nombre']}! 😊\n\n" + _texto_zonas(negocio_id, negocio, ahora), s

    if estado == "ZONA":
        if t in ("agregar", "mas", "más") and not _antes_de_la_carta(s):  # volver a sumar productos
            s["estado"] = "MENU"
            return ("Claro, sigue agregando. Elige otro producto, o escribe *0* para terminar.\n\n"
                    + _menu(negocio_id, negocio, s)), s
        if t in ("recoger", "lo recojo", "paso por el", "paso por él") and ofrece_recoger(negocio):
            s["recoger"] = True
            s.pop("zona", None)
            if _antes_de_la_carta(s):
                return _carta_o_menu(negocio_id, negocio, telefono, s,
                                     "🏃 ¡Listo! Lo recoges en el local, sin costo de domicilio."), s
            respuesta, s = _ir_a_pago(negocio_id, negocio, telefono, s)
            return "🏃 ¡Listo! Lo recoges en el local, sin domicilio.\n\n" + respuesta, s
        toque_zona = ZONA_DE_LISTA.fullmatch(t)
        if toque_zona:  # tocó un barrio, un grupo de letras ("Ver barrios") o "Ver más"
            que, a, b = toque_zona.groups()
            if que == "zona" and a and int(a) in negocio["zonas"]:
                return _elegir_zona(negocio_id, negocio, int(a), ahora, s, telefono)
            if que == "barrios" and a:
                lista = zonas.lista_de_grupo(negocio_id, negocio, int(a), ahora, int(b or 1))
                if lista is not None:
                    return lista, s
            return _texto_zonas(negocio_id, negocio, ahora), s
        if n in negocio["zonas"]:
            return _elegir_zona(negocio_id, negocio, n, ahora, s, telefono)
        if n is None and zonas.muchas(negocio):  # escribió (parte de) el nombre de su barrio
            encontradas = zonas.buscar(negocio, texto)
            if len(encontradas) == 1:
                return _elegir_zona(negocio_id, negocio, encontradas[0], ahora, s, telefono)
            escrito = " ".join(texto.split())[:40]
            if encontradas:
                return zonas.lista_de_barrios(negocio_id, negocio, encontradas, ahora,
                                              f"🔎 Encontré {len(encontradas)} barrios con «{escrito}»:"), s
            cerca = zonas.parecidas(negocio, texto)
            if cerca:
                return zonas.lista_de_barrios(negocio_id, negocio, cerca, ahora,
                                              f"🔎 No encontré «{escrito}». ¿Es alguno de estos?"), s
            return (f"😕 No encontré el barrio «{escrito}». Revisa cómo se escribe, o toca *Ver barrios*.\n\n"
                    + _texto_zonas(negocio_id, negocio, ahora)), s
        return "No entendí la zona.\n\n" + _texto_zonas(negocio_id, negocio, ahora), s

    if estado == "MISMA_DIRECCION":
        if n == 1 or RESPUESTA_SI.fullmatch(t):
            return _ir_a_pago(negocio_id, negocio, telefono, s)
        if n == 2 or RESPUESTA_NO.fullmatch(t) or t in ("otra", "otra direccion", "otra dirección"):
            s.pop("zona", None)
            s.pop("direccion", None)
            s["estado"] = "ZONA"
            return _texto_zonas(negocio_id, negocio, ahora), s
        return "Responde *1* para enviarlo a la misma dirección o *2* para darnos otra.", s

    if estado == "DIRECCION":
        direccion = " ".join(texto.split())
        if len(direccion) < 6:
            return "La dirección parece muy corta. Incluye calle, número y alguna referencia.", s
        if len(direccion) > MAX_DIRECCION:
            return f"La dirección es muy larga (máximo {MAX_DIRECCION} caracteres).", s
        if parece_tarjeta(direccion):
            return SIN_TARJETAS, s
        if ENLACE.search(direccion):
            return SIN_ENLACES, s
        s["direccion"] = direccion
        return _despues_de_la_direccion(negocio_id, negocio, telefono, s)

    if estado == "PAGO":
        metodos = pagos.metodos_pago(negocio)
        if n is not None and 1 <= n <= len(metodos):
            s["pago"] = metodos[n - 1]
            if s["pago"] == "efectivo" and not s.get("recoger"):
                s["estado"] = "EFECTIVO"
                return (f"El total es {plata(total(negocio, s))}. ¿Con cuánto vas a pagar? Así el domiciliario "
                        "lleva tu cambio listo 😉 "
                        f"Así te llevamos el cambio. Escribe el valor, o *exacto*."), s
            s["estado"] = "CONFIRMAR"
            return _resumen(negocio_id, negocio, s), s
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
        return _resumen(negocio_id, negocio, s), s

    if estado == "CONFIRMAR":
        return _confirmar(negocio_id, negocio, telefono, texto, t, n, ahora, s)

    if estado == "COMENTARIO":
        pedido_id = s.get("calificado")
        if RESPUESTA_NO.fullmatch(t) or t in ("nada", "no gracias"):
            return "Gracias por contarnos 🙏 Escribe *hola* cuando quieras pedir de nuevo.", None
        comentario = " ".join(texto.split())
        if len(comentario) < 3:
            return "Escribe tu comentario, o *no* para omitirlo.", s
        if len(comentario) > MAX_COMENTARIO:
            return f"El comentario es muy largo (máximo {MAX_COMENTARIO} caracteres). Escríbelo más corto.", s
        if parece_tarjeta(comentario):
            return SIN_TARJETAS, s
        if ENLACE.search(comentario):
            return SIN_ENLACES, s
        if pedido_id and db.comentar_calificacion(negocio_id, pedido_id, telefono, comentario):
            notificaciones.comentario_cliente(negocio, pedido_id, comentario)
        return "🙏 Gracias. El restaurante ya leyó tu comentario y lo va a tener en cuenta.", None

    if estado == "FIN":  # el pedido ya fue creado
        return _estado_del_pedido(negocio_id, s)

    return "Escribe *hola* para hacer un nuevo pedido.", None  # estado desconocido: se reinicia


def _confirmar(negocio_id, negocio, telefono, texto, t, n, ahora, s):
    """El último paso: SI, NO, una nota, un cupón o programar la hora."""
    m = CUPON.fullmatch(t)
    if m:
        return _aplicar_cupon(negocio_id, negocio, telefono, m.group(1), s)
    if t in ("cupon", "cupón"):
        return "Escribe *cupon* y el código, por ejemplo: _cupon AMIGO10_.", s
    m = PROGRAMAR.fullmatch(t)
    if m:
        para, error = _leer_programacion(negocio, m, ahora)
        if error:
            return error, s
        s["para"] = para
        return "⏰ ¡Listo! Pedido programado.\n\n" + _resumen(negocio_id, negocio, s), s
    if t in ("sin programar", "lo antes posible", "ya", "ahora") and s.get("para") and not s.get("solo_programado"):
        s.pop("para")
        return "Listo, lo preparamos lo antes posible.\n\n" + _resumen(negocio_id, negocio, s), s

    if RESPUESTA_SI.fullmatch(t):
        if s.get("para"):
            if not _programacion_vigente(negocio, s, ahora):
                s.pop("para")
                return ("La hora que programaste ya no está disponible. Escribe *programar* y otra hora "
                        "(ej: _programar 7:30 pm_)."), s
        elif s.get("solo_programado") or not horario.esta_abierto(negocio, ahora):
            if s.get("solo_programado"):
                return ("⏰ Ahora estamos cerrados: escribe *programar* y la hora en que quieres tu pedido "
                        "(ej: _programar 12:30 pm_)."), s
            return ("Uy, acabamos de cerrar y no alcanzamos a tomar tu pedido 😔\n\n"  # pudo cerrar mientras pedía
                    + horario.mensaje_cerrado(negocio)), None
        if not s.get("recoger"):  # la zona pudo cerrarse mientras pedía (o a la hora programada no se entrega)
            abierta, motivo = zonas.disponible(negocio_id, negocio, s["zona"], _momento_de_entrega(negocio, s, ahora),
                                               s.get("km"))
            if not abierta:
                s["estado"] = "ZONA"
                s.pop("zona", None)
                return f"😔 Uy, {motivo}. Elige otra opción:\n\n" + _texto_zonas(negocio_id, negocio, ahora), s
        quitados = _quitar_agotados(negocio_id, negocio, s)  # se agotó algo mientras pedía
        if quitados:
            aviso = f"😔 Se acaba de agotar: {', '.join(quitados)}. Lo quité de tu pedido.\n\n"
            zona = {"nombre": textos.RECOGE, "minimo": 0} if s.get("recoger") else zona_de(negocio, s)
            if not s["carrito"] or subtotal(negocio, s) < zona["minimo"]:
                s["estado"] = "MENU"
                return (aviso + f"Agrega otro producto (pedido mínimo para {zona['nombre']}: "
                        f"{plata(zona['minimo'])}) y luego escribe *0*.\n\n" + _menu(negocio_id, negocio, s)), s
            return aviso + _resumen(negocio_id, negocio, s), s
        # El total pudo subir después de decir "pago con..." (otra ubicación más lejos, o el dueño cambió el precio
        # del domicilio): el domiciliario no puede salir con un "cambio" negativo
        if s.get("pago") == "efectivo" and s.get("paga_con") is not None and s["paga_con"] < total(negocio, s):
            s.pop("paga_con")
            s["estado"] = "EFECTIVO"
            return (f"El total cambió: ahora es *{plata(total(negocio, s))}*. ¿Con cuánto vas a pagar? "
                    "Escribe el valor, o *exacto*."), s
        try:
            s["pedido_id"], s["referencia"], nuevo = _crear_pedido(negocio_id, negocio, telefono, s)
        except db.BeneficioNoDisponible as e:
            return _beneficio_caido(negocio_id, negocio, e.que, s)
        s["estado"] = "FIN"
        # Si nuevo es False, otro mensaje de este mismo cliente ya creó el pedido y avisó a la cocina.
        # Con link de pago la cocina se entera cuando Wompi confirma el pago (ver pagos.py)
        if nuevo and s["pago"] in (*config.AL_RECIBIR, "transferencia"):
            notificaciones.nuevo_pedido(negocio, telefono, s)
        # El efectivo se paga al entregar: solo va a Fudo desde ya si el restaurante lo pidió en el panel
        if nuevo and s["pago"] in config.AL_RECIBIR and (negocio.get("fudo") or {}).get("enviar_efectivo"):
            fudo.programar_envio(negocio_id, s["pedido_id"])
        return textos.texto_confirmacion(negocio, s), s
    if RESPUESTA_NO.fullmatch(t):
        return "Listo, cancelé tu pedido. Cuando quieras pedir otra vez, escríbeme *hola* 👋", None
    nota = " ".join(texto.split())
    if len(nota) >= 3 and n is None:  # cualquier otro texto es una nota para la cocina
        if len(nota) > MAX_NOTAS:
            return f"La nota es muy larga (máximo {MAX_NOTAS} caracteres). Escríbela más corta.", s
        if parece_tarjeta(nota):
            return SIN_TARJETAS, s
        if ENLACE.search(nota):
            return SIN_ENLACES, s
        s["notas"] = nota  # una nota nueva reemplaza la anterior (así se puede corregir)
        return "📝 Anoté tu nota.\n\n" + _resumen(negocio_id, negocio, s), s
    return "Responde *SI* para confirmar o *NO* para cancelar.", s


def _beneficio_caido(negocio_id, negocio, que, s):
    """El cupón o los sellos se gastaron/vencieron justo antes de confirmar: se quitan y se muestra el nuevo total."""
    if que == "cupon":
        s.pop("cupon", None)
        aviso = "😕 Ese cupón ya no está disponible (se agotó o venció), así que lo quité."
    else:
        s.pop("premio_sellos", None)
        aviso = "😕 Tus sellos ya se usaron en otro pedido, así que el domicilio se cobra normal."
    if s.get("pago") == "efectivo" and (s.get("paga_con") or 0) < total(negocio, s):
        s.pop("paga_con", None)
        s["estado"] = "EFECTIVO"
        return f"{aviso}\n\nEl total ahora es {plata(total(negocio, s))}. ¿Con cuánto vas a pagar? (o *exacto*)", s
    return f"{aviso}\n\n" + _resumen(negocio_id, negocio, s), s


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


DESPUES_DE_ZONA = ("DIRECCION", "PAGO", "EFECTIVO", "CONFIRMAR", "MISMA_DIRECCION")


def _cobrar_por_distancia(negocio_id, negocio, telefono, direccion, s):
    """El cliente mandó su ubicación cuando se le pregunta la zona (o la cambió después): el domicilio se cobra por
    la distancia al local, con la tabla del dueño. El precio se calcula aquí, en el servidor, siempre."""
    km = s["km"]
    abierta, motivo = zonas.disponible(negocio_id, negocio, POR_GPS, horario.ahora_en(negocio), km)
    if not abierta:
        s.pop("zona", None)
        s["estado"] = "ZONA"
        return f"📍 ¡Gracias! Pero {motivo} 😔\n\n" + _texto_zonas(negocio_id, negocio), s
    tramo = zona_de(negocio, {"zona": POR_GPS, "km": km})
    if _antes_de_la_carta(s):  # todavía no elige: la carta abre con el domicilio ya calculado
        s["zona"] = POR_GPS
        if len(direccion) >= 6:
            s["direccion"] = direccion
        minimo = f" (pedido mínimo {plata(tramo['minimo'])})" if tramo["minimo"] else ""
        return _carta_o_menu(negocio_id, negocio, telefono, s,
                             f"📍 Estás a {zonas.km_texto(km)} del local: domicilio *{plata(tramo['costo'])}*{minimo}."), s
    sub = subtotal(negocio, s)
    if sub < tramo["minimo"]:
        s.pop("zona", None)
        s["estado"] = "ZONA"
        return (f"📍 Estás a {zonas.km_texto(km)}: el pedido mínimo es {plata(tramo['minimo'])} y llevas {plata(sub)}.\n"
                "Escribe *agregar* para sumar más productos, o elige otra opción.\n\n"
                + _texto_zonas(negocio_id, negocio)), s
    cambio = s.get("zona") == POR_GPS and s["estado"] in DESPUES_DE_ZONA and s["estado"] != "DIRECCION"
    s["zona"] = POR_GPS
    precio = f"📍 Estás a {zonas.km_texto(km)} del local: domicilio *{plata(tramo['costo'])}*."
    if cambio:  # ya iba más adelante: se queda ahí, con el precio nuevo
        if s["estado"] == "CONFIRMAR":
            return f"{precio}\n\n" + _resumen(negocio_id, negocio, s), s
        return f"{precio} Sigamos donde íbamos 🙂", s
    if len(direccion) >= 6:  # WhatsApp a veces manda también la dirección escrita del lugar
        s["direccion"] = direccion
        respuesta, s = _despues_de_la_direccion(negocio_id, negocio, telefono, s)
        return f"{precio}\n📍 {direccion}\n\n" + str(respuesta), s
    s["estado"] = "DIRECCION"
    return (f"{precio}\nAhora escribe tu dirección (calle, número, apto o una referencia) para que el domiciliario "
            "te encuentre."), s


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
        local = leer_ubicacion(negocio.get("ubicacion_local"))
        if local:  # el dueño ve a cuántos km queda (y sirve para cobrar por distancia)
            s["km"] = distancia_km(local, leer_ubicacion(ubicacion))
        if usa_gps(negocio) and not s.get("recoger") and (
                s["estado"] == "ZONA" or (s.get("zona") == POR_GPS and s["estado"] in DESPUES_DE_ZONA)):
            return _cobrar_por_distancia(negocio_id, negocio, telefono, direccion, s)
        if s["estado"] == "DIRECCION":
            if len(direccion) >= 6:  # WhatsApp a veces manda también la dirección escrita del lugar
                s["direccion"] = direccion
                respuesta, s = _despues_de_la_direccion(negocio_id, negocio, telefono, s)
                return f"📍 Ubicación recibida: {direccion}\n\n" + str(respuesta), s
            return ("📍 ¡Ubicación recibida! Ahora escribe la dirección o una referencia "
                    "(barrio, casa, apto) para que el domiciliario te encuentre."), s
        if s["estado"] == "CONFIRMAR":
            return "📍 Ubicación agregada.\n\n" + _resumen(negocio_id, negocio, s), s
        return "📍 ¡Gracias! La guardo para tu pedido. Sigamos donde íbamos 🙂", s

    return _con_sesion(negocio_id, telefono, procesar)
