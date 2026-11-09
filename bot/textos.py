"""TEXTOS: todo lo que el bot le escribe al cliente. Si quieres cambiar el tono, cámbialo aquí."""
from . import config, pagos
from .calculos import plata, total
from .whatsapp import MAX_FILAS, MAX_TITULO, ConLista, fila

MAX_SIN_CATEGORIAS = 10  # hasta esta cantidad de productos se muestran todos juntos, sin pasar por categorías
SIN_CATEGORIA = "Otros"


def categorias(negocio):
    """Los números de los productos agrupados: {categoría: [números]}. Los que no tienen categoría van de últimos."""
    grupos = {}
    for num, item in negocio["menu"].items():
        grupos.setdefault(item.get("categoria") or SIN_CATEGORIA, []).append(num)
    if SIN_CATEGORIA in grupos:
        grupos[SIN_CATEGORIA] = grupos.pop(SIN_CATEGORIA)
    return grupos


def usa_categorias(negocio):
    return len(negocio["menu"]) > MAX_SIN_CATEGORIAS and len(categorias(negocio)) > 1


def _encabezado(negocio):
    return f"{negocio.get('emoji', '🍽️')} *{negocio['nombre']}*"


def _linea_producto(num, item, agotados):
    if num in agotados:
        return f"{num}. ~{item['nombre']}~ - AGOTADO"
    return f"{num}. {item['nombre']} - {plata(item['precio'])}"


def texto_menu(negocio, agotados=()):
    """El menú completo, con títulos si los productos tienen categoría."""
    lineas = [_encabezado(negocio), "Nuestro menú:", ""]
    con_titulos = any(item.get("categoria") for item in negocio["menu"].values())
    for categoria, numeros in categorias(negocio).items():
        if con_titulos:
            lineas.append(f"*{categoria}*")
        lineas += [_linea_producto(num, negocio["menu"][num], agotados) for num in numeros]
        if con_titulos:
            lineas.append("")
    if not con_titulos:
        lineas.append("")
    lineas.append("Escribe el *número* del producto que quieres.")
    return "\n".join(lineas)


def _disponibles(numeros, agotados):
    return [num for num in numeros if num not in agotados]


def _texto_categorias(negocio, agotados):
    lineas = [_encabezado(negocio), "¿Qué se te antoja?", ""]
    for i, (nombre, numeros) in enumerate(categorias(negocio).items(), start=1):
        lineas.append(f"{i}. {nombre}" if _disponibles(numeros, agotados) else f"{i}. ~{nombre}~ - AGOTADO")
    lineas += ["", "Escribe el *número* de la categoría."]
    return "\n".join(lineas)


def _texto_categoria(negocio, categoria, agotados):
    lineas = [f"*{categoria}*", ""]
    lineas += [_linea_producto(num, negocio["menu"][num], agotados) for num in categorias(negocio)[categoria]]
    lineas += ["", "Escribe el *número* del producto, *volver* para ver las categorías, o *0* para terminar."]
    return "\n".join(lineas)


def _filas_productos(negocio, numeros, agotados):
    filas = []
    for num in _disponibles(numeros, agotados):
        item = negocio["menu"][num]
        # Si el nombre no cabe en el título, se ve completo en la descripción
        detalle = plata(item["precio"]) if len(item["nombre"]) <= MAX_TITULO else f"{plata(item['precio'])} · {item['nombre']}"
        filas.append(fila(f"lista:producto:{num}", item["nombre"], detalle))
    return filas


def _paginar(filas, fijas, pagina, prefijo):
    """WhatsApp acepta pocas opciones por lista: si no caben, se agrega "Ver más". Las fijas salen siempre."""
    if len(filas) + len(fijas) <= MAX_FILAS:
        return filas + fijas
    por_pagina = MAX_FILAS - len(fijas) - 1
    paginas = -(-len(filas) // por_pagina)
    pagina = (pagina - 1) % paginas + 1
    inicio = (pagina - 1) * por_pagina
    mas = fila(f"{prefijo}:{pagina % paginas + 1}", "➡️ Ver más", f"Página {pagina} de {paginas}")
    return filas[inicio:inicio + por_pagina] + [mas] + fijas


def menu_cliente(negocio, agotados=(), categoria=None, con_terminar=False, pagina=1):
    """Lo que ve el cliente al pedir: las categorías, los productos de una categoría o, si el menú es corto o
    no tiene categorías, todos los productos."""
    terminar = [fila("lista:terminar", "✅ Terminar pedido")] if con_terminar else []
    if not usa_categorias(negocio):
        filas = _filas_productos(negocio, negocio["menu"], agotados)
        return ConLista(texto_menu(negocio, agotados),
                        f"{_encabezado(negocio)}\nToca *Ver menú* y elige lo que quieres.",
                        _paginar(filas, terminar, pagina, "lista:productos"))
    grupos = categorias(negocio)
    if categoria not in grupos:
        filas = []
        for i, (nombre, numeros) in enumerate(grupos.items(), start=1):
            cuantos = len(_disponibles(numeros, agotados))
            if cuantos:
                filas.append(fila(f"lista:categoria:{i}", nombre, f"{cuantos} producto{'s' if cuantos > 1 else ''}"))
        return ConLista(_texto_categorias(negocio, agotados),
                        f"{_encabezado(negocio)}\nToca *Ver menú* y elige una categoría.",
                        _paginar(filas, terminar, pagina, "lista:categorias"))
    indice = list(grupos).index(categoria) + 1
    filas = _filas_productos(negocio, grupos[categoria], agotados)
    fijas = [fila("lista:categorias:1", "⬅️ Ver categorías")] + terminar
    return ConLista(_texto_categoria(negocio, categoria, agotados),
                    f"*{categoria}*\nToca *Ver menú* y elige lo que quieres.",
                    _paginar(filas, fijas, pagina, f"lista:categoria:{indice}"))


def texto_aviso_privacidad(negocio):
    """Se muestra al inicio de cada conversación (Ley 1581 de 2012, Colombia)."""
    politica = f" Política: {negocio['politica_datos']}." if negocio.get("politica_datos") else ""
    return (f"🔒 Usamos tu nombre, teléfono y dirección solo para tu pedido.{politica} "
            f"Escribe *borrar mis datos* cuando quieras.\n\n")


def enlace_whatsapp(telefono):
    """Enlace wa.me para abrir el chat con un celular de Colombia de un solo toque, o None si no es celular.
    El panel guarda el teléfono solo con números: 3001234567 o 573001234567. Un fijo (601...) no tiene enlace."""
    numero = "".join(c for c in str(telefono or "") if c.isdigit())
    if len(numero) == 10 and numero.startswith("3"):
        numero = "57" + numero
    if len(numero) == 12 and numero.startswith("573"):
        return f"https://wa.me/{numero}"
    return None


def texto_persona(negocio, abierto, pidiendo):
    """Respuesta cuando el cliente pide hablar con una persona. pidiendo: va en medio de un pedido."""
    cuando = "lo antes posible" if abierto else "cuando abramos"
    lineas = [f"👤 Ya le avisamos a {negocio['nombre']}: una persona te contactará {cuando} a este número."]
    if negocio.get("telefono_local"):
        enlace = enlace_whatsapp(negocio["telefono_local"])
        if enlace:  # celular: un toque abre el chat, sin tener que guardar el número
            lineas.append(f"Si prefieres, toca aquí para escribirle directo al local:\n{enlace}")
        else:       # fijo: WhatsApp lo muestra como número para llamar
            lineas.append(f"Si prefieres, llama al *{negocio['telefono_local']}*.")
    if pidiendo:
        lineas.append("Tu pedido sigue aquí: responde a la última pregunta cuando quieras seguir.")
    return "\n\n".join(lineas)


def texto_zonas(negocio):
    lineas = ["📍 ¿A qué zona va el domicilio?", ""]
    for num, z in negocio["zonas"].items():
        lineas.append(f"{num}. {z['nombre']} - domicilio {plata(z['costo'])} "
                      f"(pedido mínimo {plata(z['minimo'])})")
    lineas += ["", "Escribe el *número* de tu zona."]
    return "\n".join(lineas)


def texto_pagos(negocio):
    lineas = ["💳 ¿Cómo vas a pagar?", ""]
    for i, m in enumerate(pagos.metodos_pago(negocio), start=1):
        lineas.append(f"{i}. {config.NOMBRE_PAGO[m]}")
    lineas += ["", "Escribe el *número* de la opción."]
    return "\n".join(lineas)


def texto_cambio(negocio, s):
    if s["pago"] == "efectivo" and s.get("paga_con"):
        cambio = s["paga_con"] - total(negocio, s)
        return f" (pagas con {plata(s['paga_con'])}, cambio {plata(cambio)})" if cambio else " (pago exacto)"
    return ""


def texto_resumen(negocio, s):
    zona = negocio["zonas"][s["zona"]]
    lineas = ["🧾 *Resumen de tu pedido*"]
    for num, cant in s["carrito"].items():
        item = negocio["menu"][num]
        lineas.append(f"• {cant} x {item['nombre']} = {plata(item['precio'] * cant)}")
    lineas += [
        f"Domicilio ({zona['nombre']}): {plata(zona['costo'])}",
        f"*Total: {plata(total(negocio, s))}*",
        "",
        f"👤 {s['nombre']}",
        f"📍 {zona['nombre']}, {s['direccion']}" + (" (ubicación enviada ✅)" if s.get("ubicacion") else ""),
        f"💳 {config.NOMBRE_PAGO[s['pago']]}" + texto_cambio(negocio, s),
    ]
    if s.get("notas"):
        lineas.append(f"📝 Nota: {s['notas']}")
    lineas += [
        "",
        "¿Confirmas? Responde *SI* o *NO*.",
        "Si quieres, antes escribe una nota para la cocina (ej: _sin cebolla_)." if not s.get("notas")
        else "Para cambiar la nota, escribe la nueva.",
    ]
    return "\n".join(lineas)


def link_mapa(ubicacion):
    return f"https://maps.google.com/?q={ubicacion}" if ubicacion else ""


def tiempo_entrega(negocio):
    return negocio.get("tiempo_entrega") or config.TIEMPO_ENTREGA


def texto_confirmacion(negocio, s):
    valor = plata(total(negocio, s))
    if s["pago"] == "efectivo":
        return (f"🎉 ¡Pedido confirmado! Llegará en aproximadamente {tiempo_entrega(negocio)}. "
                f"Pagas {valor} en efectivo al recibirlo.")
    if s["pago"] == "transferencia":
        return (f"🎉 ¡Pedido recibido! Para despacharlo, transfiere *{valor}* a:\n"
                f"{negocio['pagos']['transferencia']}\n\n"
                f"Luego envía la captura del comprobante por este chat. "
                f"Cuando el negocio la verifique, tu pedido sale (≈ {tiempo_entrega(negocio)}).")
    link = pagos.generar_link_pago(negocio, total(negocio, s), s["referencia"])
    minutos = pagos.minutos_expira(negocio)
    return (f"🎉 ¡Pedido recibido! Paga *{valor}* en este link (vale por {minutos} minutos):\n{link}\n\n"
            f"Apenas se confirme el pago te avisamos aquí y tu pedido sale (≈ {tiempo_entrega(negocio)}).")


def texto_resultado_pago(negocio, resultado):
    """Mensaje al cliente cuando Wompi avisa el resultado de su pago."""
    if resultado["estado"] == "APROBADO":
        extra = (" Como tu pedido ya estaba cerrado (link vencido o pago anterior rechazado), "
                 "el negocio confirmará contigo antes de despachar."
                 if resultado["tardio"] else "")
        return f"✅ ¡Pago recibido! Tu pedido ya está en preparación (≈ {tiempo_entrega(negocio)}).{extra}"
    if resultado["estado"] == "REVISAR":
        return "Recibimos tu pago, pero el valor no coincide con el pedido. El negocio se comunicará contigo."
    return "😕 Tu pago no fue aprobado. Escribe *hola* para hacer el pedido de nuevo o elegir otro método de pago."
