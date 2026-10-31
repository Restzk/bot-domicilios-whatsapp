"""TEXTOS: todo lo que el bot le escribe al cliente. Si quieres cambiar el tono, cámbialo aquí."""
from . import config, pagos
from .calculos import plata, total


def texto_menu(negocio, agotados=()):
    lineas = [f"{negocio.get('emoji', '🍽️')} *{negocio['nombre']}*", "Nuestro menú:", ""]
    for num, item in negocio["menu"].items():
        if num in agotados:
            lineas.append(f"{num}. ~{item['nombre']}~ - AGOTADO")
        else:
            lineas.append(f"{num}. {item['nombre']} - {plata(item['precio'])}")
    lineas += ["", "Escribe el *número* del producto que quieres."]
    return "\n".join(lineas)


def texto_aviso_privacidad(negocio):
    """Se muestra solo en el primer mensaje de cada cliente (Ley 1581 de 2012, Colombia)."""
    politica = f" Política: {negocio['politica_datos']}." if negocio.get("politica_datos") else ""
    return (f"🔒 Usamos tu nombre, teléfono y dirección solo para tu pedido.{politica} "
            f"Escribe *borrar mis datos* cuando quieras.\n\n")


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


def texto_confirmacion(negocio, s):
    valor = plata(total(negocio, s))
    if s["pago"] == "efectivo":
        return (f"🎉 ¡Pedido confirmado! Llegará en aproximadamente {config.TIEMPO_ENTREGA}. "
                f"Pagas {valor} en efectivo al recibirlo.")
    if s["pago"] == "transferencia":
        return (f"🎉 ¡Pedido recibido! Para despacharlo, transfiere *{valor}* a:\n"
                f"{negocio['pagos']['transferencia']}\n\n"
                f"Luego envía la captura del comprobante por este chat. "
                f"Cuando el negocio la verifique, tu pedido sale (≈ {config.TIEMPO_ENTREGA}).")
    link = pagos.generar_link_pago(negocio, total(negocio, s), s["referencia"])
    minutos = pagos.minutos_expira(negocio)
    return (f"🎉 ¡Pedido recibido! Paga *{valor}* en este link (vale por {minutos} minutos):\n{link}\n\n"
            f"Apenas se confirme el pago te avisamos aquí y tu pedido sale (≈ {config.TIEMPO_ENTREGA}).")


def texto_resultado_pago(resultado):
    """Mensaje al cliente cuando Wompi avisa el resultado de su pago."""
    if resultado["estado"] == "APROBADO":
        extra = (" Como tu pedido ya estaba cerrado (link vencido o pago anterior rechazado), "
                 "el negocio confirmará contigo antes de despachar."
                 if resultado["tardio"] else "")
        return f"✅ ¡Pago recibido! Tu pedido ya está en preparación (≈ {config.TIEMPO_ENTREGA}).{extra}"
    if resultado["estado"] == "REVISAR":
        return "Recibimos tu pago, pero el valor no coincide con el pedido. El negocio se comunicará contigo."
    return "😕 Tu pago no fue aprobado. Escribe *hola* para hacer el pedido de nuevo o elegir otro método de pago."
