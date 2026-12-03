"""TEXTOS: todo lo que el bot le escribe al cliente. Si quieres cambiar el tono, cámbialo aquí."""
from datetime import datetime
from zoneinfo import ZoneInfo

from . import config, pagos
from .calculos import (descuento_cupon, domicilio, extras_elegidos, mitad_elegida, nombre_mitades, opciones_mitad, plata,
                       precio_unidad, sabores_elegidos, subtotal,
                       total, zona_de)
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
    descripcion = f"\n   _{item['descripcion']}_" if item.get("descripcion") else ""
    return f"{num}. {item['nombre']} - {plata(item['precio'])}{descripcion}"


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
        if item.get("descripcion") and len(item["nombre"]) <= MAX_TITULO:  # el resto se corta con "…"
            detalle += f" · {item['descripcion']}"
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


def texto_pagos(negocio):
    lineas = ["💳 ¿Cómo prefieres pagar?", ""]
    for i, m in enumerate(pagos.metodos_pago(negocio), start=1):
        lineas.append(f"{i}. {config.NOMBRE_PAGO[m]}")
    lineas += ["", "Escribe el *número* de la opción."]
    return "\n".join(lineas)


def texto_cambio(negocio, s):
    if s["pago"] == "efectivo" and s.get("paga_con"):
        cambio = s["paga_con"] - total(negocio, s)
        return f" (pagas con {plata(s['paga_con'])}, cambio {plata(cambio)})" if cambio else " (pago exacto)"
    return ""


def sabores_en_texto(sabores):
    """["Chocolate", "Vainilla", "Chocolate"] -> "2 Chocolate, Vainilla" (las repetidas se juntan)."""
    cuenta = {}
    for sabor in sabores:
        cuenta[sabor] = cuenta.get(sabor, 0) + 1
    return ", ".join(f"{c} {x}" if c > 1 else x for x, c in cuenta.items())


def nombre_con_extras(nombre, extras, sabores=None, mitad=None):
    """"Hamburguesa" + [Tocineta, Sin cebolla] -> "Hamburguesa (+ Tocineta, Sin cebolla)".
    Con sabores (helados): "Vaso Doble [Chocolate, Vainilla] (+ Maní)".
    Con mitad (pizza mitad y mitad): "Hawaiana / Pepperoni · Junior"."""
    if mitad:
        nombre = nombre_mitades(nombre, mitad)
    if sabores:
        nombre = f"{nombre} [{sabores_en_texto(sabores)}]"
    if not extras:
        return nombre
    return f"{nombre} (+ {', '.join(e['nombre'] for e in extras)})"


def nombre_mitad(negocio, s, num):
    """El nombre de la segunda mitad que el cliente eligió para la pizza num, o None si va entera."""
    otra = mitad_elegida(negocio, s, num)
    return negocio["menu"][otra]["nombre"] if otra is not None else None


def texto_mitades(negocio, num, unidades=1):
    """¿Entera o mitad y mitad? Escribe 0 para entera, o el número del sabor de la otra mitad."""
    item = negocio["menu"][num]
    opciones = opciones_mitad(negocio, num)
    aplica = f" (aplica a tus {unidades} pizzas)" if unidades > 1 else ""
    base = item["nombre"].partition(" · ")[0]
    lineas = [f"🍕 *{item['nombre']}*{aplica}: puedes pedirla entera o con *dos sabores diferentes* (mitad y mitad).", "",
              f"0. Entera, solo {base}"]
    lineas += [f"{i + 1}. Mitad {base} + mitad {negocio['menu'][n]['nombre'].partition(' · ')[0]}" for i, n in enumerate(opciones)]
    lineas += ["", f"Escribe *0* para entera, o el *número* (o el nombre) del sabor que va en la otra mitad."]
    return "\n".join(lineas)


def texto_item(it):
    """Una línea de un pedido guardado: "2 x Hamburguesa (+ Tocineta)". it viene de pedidos.items (JSON)."""
    return f"{it['cantidad']} x {nombre_con_extras(it['nombre'], it.get('extras'), it.get('sabores'), it.get('mitad'))}"


BOTON_ADICIONES = "Ver opciones"


def texto_adiciones(negocio, num, unidades=1, elegidos=(), pagina=1):
    """La pregunta de adiciones de un producto, como lista para tocar: cada toque agrega o quita una adición
    (las elegidas salen con ✅) y "Listo" sigue con el pedido. WhatsApp no deja marcar varias opciones en una
    lista, por eso se vuelve a mostrar después de cada toque. elegidos: índices (desde 0) ya marcados.
    El texto numerado de siempre sigue sirviendo: si la lista no llega, el cliente escribe "1,3".
    Si no caben en una lista (más de 9, como las 11 adiciones de pizza de Bambinos), la lista va por páginas con
    "Ver más"; pagina dice cuál se muestra."""
    item = negocio["menu"][num]
    adiciones = item.get("adiciones") or []
    elegidos = {i for i in elegidos if isinstance(i, int) and 0 <= i < len(adiciones)}
    aplica = f" (aplica a tus {unidades} unidades)" if unidades > 1 else ""
    pregunta = f"➕ ¿Le agregas algo a tu *{item['nombre']}*?{aplica}"
    incluidas = item.get("incluidas") or 0
    if incluidas:  # "El helado viene con 1 topping": las primeras van por cuenta de la casa
        pregunta += (f"\n🎁 Incluye {incluidas} {'opción' if incluidas == 1 else 'opciones'} sin costo; "
                     "desde ahí cada una vale lo que dice la lista.")
    llevas = ("\n🧾 Llevas: " + ", ".join(adiciones[i]["nombre"] for i in sorted(elegidos))) if elegidos else ""

    lineas = [pregunta + llevas, ""]
    for i, a in enumerate(adiciones):
        marca = "✅ " if i in elegidos else ""
        lineas.append(f"{i + 1}. {marca}{a['nombre']}" + (f" +{plata(a['precio'])}" if a["precio"] else ""))
    lineas += ["", "Escribe los números separados por coma (ej: *1,3*), o *0* si no quieres nada."]

    # Las últimas filas son fijas: la lista de WhatsApp admite 10.
    #  - hasta 8 adiciones: todas + "Listo" + "Sin adiciones"
    #  - 9 (p. ej. los toppings de unas fresas con crema): las 9 + "Listo" ("sin adiciones" se escribe con *0*)
    #  - más de 9: páginas de 8 + "Ver más" + "Listo"
    listo = fila(f"lista:adiciones:{num}:listo", "👍 Listo", "Seguir con mi pedido")
    if len(adiciones) <= MAX_FILAS - 2:
        desde, hasta = 0, len(adiciones)
        fijas = [listo, fila(f"lista:adiciones:{num}:nada", "🚫 Sin adiciones", "No quiero nada extra")]
    elif len(adiciones) <= MAX_FILAS - 1:
        desde, hasta, fijas = 0, len(adiciones), [listo]
    else:
        por_pagina = MAX_FILAS - 2
        paginas = -(-len(adiciones) // por_pagina)
        pagina = (pagina - 1) % paginas + 1
        desde, hasta = (pagina - 1) * por_pagina, min(pagina * por_pagina, len(adiciones))
        siguiente = pagina % paginas + 1
        fijas = [fila(f"lista:adiciones:{num}:pagina:{siguiente}", "➡️ Ver más",
                      f"Página {pagina} de {paginas}"), listo]
    filas = [fila(f"lista:adicion:{num}:{i + 1}", ("✅ " if i in elegidos else "") + adiciones[i]["nombre"],
                  f"+{plata(adiciones[i]['precio'])}" if adiciones[i]["precio"] else "Sin costo")
             for i in range(desde, hasta)]
    filas += fijas
    cuerpo = (pregunta + llevas + "\n\nToca *Ver opciones*: lo que toques se agrega (si lo tocas otra vez, se quita). "
              "Cuando termines, toca *Listo*.")
    return ConLista("\n".join(lineas), cuerpo, filas, BOTON_ADICIONES)


def texto_sabores(negocio, num, elegidos=(), unidades=1):
    """La pregunta de sabores de un producto con bolas de helado: una lista para tocar, una bola por toque
    (los sabores se pueden repetir). elegidos: los sabores ya tocados, en orden. También se puede escribir el
    número (o varios, "1,3"). Son hasta 10 sabores: caben todos en una lista de WhatsApp."""
    item = negocio["menu"][num]
    sabores = item.get("sabores") or []
    bolas = item.get("bolas") or 1
    ya = len(elegidos)
    aplica = f" (aplica a tus {unidades} unidades)" if unidades > 1 else ""
    pregunta = f"🍨 Elige el sabor de la bola {ya + 1} de {bolas} de tu *{item['nombre']}*{aplica}."
    llevas = ("\n🧾 Llevas: " + sabores_en_texto(elegidos)) if elegidos else ""
    lineas = [pregunta + llevas, ""] + [f"{i + 1}. {x}" for i, x in enumerate(sabores)]
    lineas += ["", "Escribe el *número* del sabor" + (f" (o varios separados por coma, hasta {bolas - ya})"
                                                       if bolas - ya > 1 else "") + "."]
    filas = [fila(f"lista:sabor:{num}:{i + 1}", x) for i, x in enumerate(sabores[:MAX_FILAS])]
    cuerpo = pregunta + llevas + "\n\nToca *Ver sabores* y elige uno."
    return ConLista("\n".join(lineas), cuerpo, filas, BOTON_SABORES)


BOTON_SABORES = "Ver sabores"


def hora_local(negocio, utc_iso):
    """"2026-11-15T00:30:00+00:00" -> "sáb 7:30 p. m." en la hora del negocio."""
    momento = datetime.fromisoformat(utc_iso).astimezone(ZoneInfo(negocio["zona_horaria"]))
    dia = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"][momento.weekday()]
    hora = momento.strftime("%I:%M").lstrip("0")
    return f"{dia} {hora} {'a. m.' if momento.hour < 12 else 'p. m.'}"


RECOGE = "Recoge en el local"  # lo que se guarda como "zona" de un pedido para recoger


def direccion_local(negocio):
    return (negocio.get("recoger") or {}).get("direccion") or "el local"


def tiempo_recoger(negocio):
    return (negocio.get("recoger") or {}).get("tiempo") or tiempo_entrega(negocio)


def texto_resumen(negocio, s, hay_cupones=False):
    lineas = ["🧾 *Resumen de tu pedido*"]
    for num, cant in s["carrito"].items():
        nombre = nombre_con_extras(negocio["menu"][num]["nombre"], extras_elegidos(negocio, s, num),
                                   sabores_elegidos(negocio, s, num), nombre_mitad(negocio, s, num))
        lineas.append(f"• {cant} x {nombre} = {plata(precio_unidad(negocio, s, num) * cant)}")
    if s.get("recoger"):
        entrega = f"🏃 Lo recoges en: {direccion_local(negocio)}"
    else:
        zona = zona_de(negocio, s)
        lineas.append(f"Domicilio ({zona['nombre']}): {plata(zona['costo'])}")
        entrega = f"📍 {zona['nombre']}, {s['direccion']}" + (" (ubicación enviada ✅)" if s.get("ubicacion") else "")
    if s.get("premio_sellos"):
        lineas.append(f"🎁 Domicilio GRATIS por tus sellos: -{plata(domicilio(negocio, s))}")
    if s.get("cupon"):
        lineas.append(f"🎟️ Cupón {s['cupon']['codigo']}: -{plata(descuento_cupon(subtotal(negocio, s), s['cupon']))}")
    lineas += [
        f"*Total: {plata(total(negocio, s))}*",
        "",
        f"👤 {s['nombre']}",
        entrega,
        f"💳 {config.NOMBRE_PAGO[s['pago']]}" + texto_cambio(negocio, s),
    ]
    if s.get("para"):
        lineas.append(f"⏰ Programado para: *{hora_local(negocio, s['para'])}*")
    if s.get("notas"):
        lineas.append(f"📝 Nota: {s['notas']}")
    lineas += [
        "",
        "¿Te lo confirmo así? Responde *SI* para enviarlo a la cocina, o *NO* si prefieres cancelarlo.",
        "Si quieres, antes escribe una nota para la cocina (ej: _sin cebolla_)." if not s.get("notas")
        else "Para cambiar la nota, escribe la nueva.",
    ]
    if hay_cupones and not s.get("cupon"):
        lineas.append("🎟️ ¿Tienes un cupón? Escribe *cupon* y el código (ej: _cupon AMIGO10_).")
    if not s.get("para"):
        lineas.append("⏰ ¿Lo quieres para más tarde? Escribe *programar* y la hora (ej: _programar 7:30 pm_).")
    return "\n".join(lineas)


ETAPAS = ("Recibido", "En preparación", "En camino", "Entregado")
ETAPAS_RECOGER = ("Recibido", "En preparación", "Listo para recoger", "Entregado")


def etapa_del_pedido(pedido):
    """En qué etapa va: 0 recibido (esperando pago), 1 en preparación, 2 en camino, 3 entregado."""
    if pedido["entrega"] == "ENTREGADO":
        return 3
    if pedido["entrega"] == "EN_CAMINO":
        return 2
    return 1 if pedido["estado_pago"] in ("CONTRA_ENTREGA", "APROBADO") else 0


def linea_de_tiempo(pedido):
    """✅ Recibido → ✅ En preparación → 🛵 En camino → ⬜ Entregado"""
    actual = etapa_del_pedido(pedido)
    recoge = "recoger" in pedido.keys() and pedido["recoger"]
    partes = []
    for i, nombre in enumerate(ETAPAS_RECOGER if recoge else ETAPAS):
        if i < actual or (i == actual == 3):
            icono = "✅"
        elif i == actual:
            icono = ("🛍️" if recoge else "🛵") if i == 2 else "👨‍🍳" if i == 1 else "⏳"
        else:
            icono = "⬜"
        partes.append(f"{icono} {nombre}")
    return "\n".join(partes)


def texto_sellos(cuenta, meta):
    """Cómo va la tarjeta de sellos del cliente."""
    if cuenta >= meta:
        return f"🎁 ¡Completaste tus {meta} sellos! Tu próximo domicilio es *GRATIS*."
    return f"⭐ Llevas {cuenta} de {meta} sellos. Al completar {meta}, tu domicilio es gratis."


def link_mapa(ubicacion):
    return f"https://maps.google.com/?q={ubicacion}" if ubicacion else ""


def tiempo_entrega(negocio):
    return negocio.get("tiempo_entrega") or config.TIEMPO_ENTREGA


def texto_confirmacion(negocio, s):
    valor = plata(total(negocio, s))
    seguimiento = ("\n\n📦 Escribe *estado* cuando quieras para ver cómo va tu pedido."
                   "\n👤 ¿Necesitas algo? Escribe *asesor* y te atiende una persona.")
    if s.get("para"):  # sin punto final: la hora ya termina en "p. m."
        cuando = f"⏰ Lo tendremos listo para el *{hora_local(negocio, s['para'])}*"
    elif s.get("recoger"):
        cuando = (f"Estará listo en unos {tiempo_recoger(negocio)} en {direccion_local(negocio)}. "
                  "Te avisamos por aquí cuando puedas pasar por él.")
    else:
        cuando = f"Te llega en unos {tiempo_entrega(negocio)}."
    if s["pago"] in config.AL_RECIBIR:
        al = "al recogerlo" if s.get("recoger") else "al recibirlo"
        como = "en efectivo" if s["pago"] == "efectivo" else config.COMO_PAGA[s["pago"]].split(" (")[0]
        aviso = f"\n{config.AVISO_TARJETA}" if s["pago"] == "tarjeta_entrega" else ""
        return (f"🎉 ¡Pedido confirmado! Gracias por pedirnos 🙌 {cuando}\nPagas {valor} {como} {al}."
                f"{aviso}{seguimiento}")
    sale_o_listo = (f"estará listo en unos {tiempo_recoger(negocio)} en {direccion_local(negocio)}" if s.get("recoger")
                    else f"tu pedido sale (≈ {tiempo_entrega(negocio)})")
    if s["pago"] == "transferencia":
        return (f"🎉 ¡Pedido recibido! Para despacharlo, transfiere *{valor}* a:\n"
                f"{negocio['pagos']['transferencia']}\n\n"
                f"Luego envía la captura del comprobante por este chat. "
                f"Cuando el negocio la verifique, {sale_o_listo}.{seguimiento}")
    link = pagos.generar_link_pago(negocio, total(negocio, s), s["referencia"])
    minutos = pagos.minutos_expira(negocio)
    sale = cuando if s.get("para") or s.get("recoger") else (
        f"Tu pedido sale apenas se confirme (≈ {tiempo_entrega(negocio)}).")
    return (f"🎉 ¡Pedido recibido! Gracias por pedirnos 🙌 Paga *{valor}* en este link "
            f"(vale por {minutos} minutos):\n{link}\n\n"
            f"Apenas se confirme el pago te avisamos aquí. {sale}{seguimiento}")


def texto_resultado_pago(negocio, resultado):
    """Mensaje al cliente cuando Wompi avisa el resultado de su pago."""
    if resultado["estado"] == "APROBADO":
        extra = (" Como tu pedido ya estaba cerrado (link vencido o pago anterior rechazado), "
                 "el negocio confirmará contigo antes de despachar."
                 if resultado["tardio"] else "")
        pedido = resultado.get("pedido")
        para = pedido["para"] if pedido is not None and "para" in pedido.keys() else None
        if para:
            return f"✅ ¡Pago recibido! Tu pedido quedó programado para el *{hora_local(negocio, para)}*.{extra}"
        if pedido is not None and "recoger" in pedido.keys() and pedido["recoger"]:
            return (f"✅ ¡Pago recibido! Tu pedido ya está en preparación (≈ {tiempo_recoger(negocio)}). "
                    f"Te avisamos cuando puedas pasar por él a {direccion_local(negocio)}.{extra}")
        return f"✅ ¡Pago recibido! Tu pedido ya está en preparación (≈ {tiempo_entrega(negocio)}).{extra}"
    if resultado["estado"] == "REVISAR":
        return "Recibimos tu pago, pero el valor no coincide con el pedido. El negocio se comunicará contigo."
    return "😕 Tu pago no fue aprobado. Escribe *hola* para hacer el pedido de nuevo o elegir otro método de pago."
