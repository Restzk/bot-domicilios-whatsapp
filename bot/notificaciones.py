"""
NOTIFICACIONES: los avisos que recibe el negocio (cocina o dueño).
Si el negocio tiene "dueno_telefono", le llegan por WhatsApp desde el número del bot. Solo el simulador los
imprime en consola (AVISOS_EN_CONSOLA=1): en el hosting la consola queda guardada en los logs, y ahí no deben
quedar nombres, teléfonos ni direcciones de clientes (ni "borrar mis datos" podría borrarlos de ahí).

Regla de 24 horas de Meta: un mensaje normal solo llega si el dueño le escribió al bot en las últimas
24 h. Si no llega y el negocio tiene "plantilla_aviso" configurada, se manda esa plantilla aprobada
(ver README) para que el aviso nunca se pierda. El dueño escribe *pedidos* y ve el detalle.
"""
import json
import os

from . import config, whatsapp
from .calculos import domicilio, items_del_carrito, plata, total, tramo_km, usa_gps, zona_de
from .textos import RECOGE, hora_local, link_mapa, texto_cambio, texto_item


def _a_consola(texto):
    """Copia del aviso en la consola, solo para el simulador. Si la consola no soporta emojis (algunas de
    Windows), se cambian por "?" en vez de fallar: un registro nunca debe impedir que el pedido se guarde
    ni que el aviso le llegue al dueño."""
    if os.environ.get("AVISOS_EN_CONSOLA") != "1":
        return
    try:
        print(f"\n{texto}\n")
    except UnicodeEncodeError:
        print(f"\n{texto}\n".encode("ascii", "replace").decode("ascii"))


def _avisar(negocio, texto, imagen=None, resumen=None):
    """resumen: texto corto de una línea para la plantilla (si no se da, se usa la primera línea)."""
    _a_consola(texto)
    dueno = negocio.get("dueno_telefono")
    if not dueno:
        return
    if imagen and whatsapp.reenviar_imagen(negocio["phone_id"], dueno, imagen, texto):
        return
    if whatsapp.enviar(negocio["phone_id"], dueno, texto):
        return
    plantilla = negocio.get("plantilla_aviso")
    if plantilla:
        whatsapp.enviar_plantilla(negocio["phone_id"], dueno, plantilla,
                                  negocio.get("plantilla_idioma", "es"), [resumen or texto.splitlines()[0]])


def _alerta_distancia(negocio, km, zona):
    """Si eligió un barrio pero su ubicación queda donde el domicilio cuesta MÁS, se le avisa al dueño: puede ser un
    error o alguien eligiendo un barrio más barato. Nadie se bloquea: el domiciliario confirma y cobra la diferencia."""
    if km is None or not usa_gps(negocio):
        return None
    barrio = next((z for z in negocio["zonas"].values() if z["nombre"] == zona), None)
    tramo = tramo_km(negocio, km)
    if barrio is None:
        return None
    if tramo is None:
        return f"  ⚠️ OJO: eligió {zona}, pero su ubicación queda a {km} km, fuera de cobertura. Confirma la dirección."
    if tramo["costo"] > barrio["costo"]:
        return (f"  ⚠️ OJO: eligió {zona} ({plata(barrio['costo'])}), pero su ubicación queda a {km} km "
                f"(por distancia serían {plata(tramo['costo'])}). Confirma la dirección.")
    return None


def _lineas_pedido(nombre, telefono, zona, direccion, ubicacion, notas, items, negocio=None, para=None, km=None):
    """El cuerpo común de los avisos de pedido: cliente, entrega y productos.
    items: [{"nombre": ..., "cantidad": ..., "extras": [...]}], igual que se guarda en la base."""
    lineas = []
    if para and negocio:
        lineas.append(f"  ⏰ PROGRAMADO para {hora_local(negocio, para)} (no es para ya)")
    lineas += [f"  cliente: {nombre}  tel: {telefono}", f"  entrega: {zona}, {direccion}"]
    if ubicacion:
        distancia = f" ({str(km).replace('.', ',')} km del local)" if km is not None else ""
        lineas.append(f"  mapa: {link_mapa(ubicacion)}{distancia}")
    alerta = _alerta_distancia(negocio, km, zona) if negocio else None
    if alerta:
        lineas.append(alerta)
    if notas:
        lineas.append(f"  📝 NOTA: {notas}")
    return lineas + [f"  {texto_item(it)}" for it in items]


def _cuando_sale(pedido_id, recoge):
    if recoge:
        return f"  🏃 LO RECOGE EN EL LOCAL. Cuando esté listo escribe: listo {pedido_id}"
    return f"  Cuando salga el domiciliario escribe: salio {pedido_id}"


def _linea_descuento(descuento, cupon=None, premio_sellos=0):
    partes = ([f"cupón {cupon}"] if cupon else []) + (["domicilio gratis por sellos"] if premio_sellos else [])
    return f"  descuento: -{plata(descuento)} ({', '.join(partes)})" if descuento else None


def nuevo_pedido(negocio, telefono, s):
    """Pedido confirmado con efectivo o transferencia."""
    recoge = s.get("recoger")
    valor = plata(total(negocio, s))
    if s["pago"] == "efectivo":
        pago = f"COBRAR AL RECOGER {valor}" if recoge else f"COBRAR AL ENTREGAR {valor}{texto_cambio(negocio, s)}"
    elif s["pago"] == "tarjeta_entrega":
        pago = (f"💳 COBRAR {valor} CON TARJETA EN LA CAJA" if recoge
                else f"💳 LLEVAR DATÁFONO: cobrar {valor} con tarjeta al entregar")
    elif s["pago"] == "qr_entrega":
        pago = (f"📱 COBRAR {valor} CON QR O BRE-B" + ("" if recoge else " AL ENTREGAR (llevar el QR)")
                + ". Entrega solo cuando el pago aparezca en la app del banco del restaurante: un pantallazo no vale")
    else:
        pago = f"{config.NOMBRE_PAGO[s['pago']]} {valor}  (PENDIENTE: no despachar hasta ver el pago)"
    lineas = [f"{'🏃' if recoge else '🛵'} [NUEVO PEDIDO #{s['pedido_id']}{' PARA RECOGER' if recoge else ''}] "
              f"{negocio['nombre']}"]
    zona, direccion = (RECOGE, "en el local") if recoge else (zona_de(negocio, s)["nombre"], s["direccion"])
    lineas += _lineas_pedido(s["nombre"], telefono, zona, direccion, s.get("ubicacion"), s.get("notas"),
                             items_del_carrito(negocio, s), negocio, s.get("para"), s.get("km"))
    sin_descuento = sum(it["precio"] * it["cantidad"] for it in items_del_carrito(negocio, s)) + domicilio(negocio, s)
    descuento = _linea_descuento(sin_descuento - total(negocio, s), (s.get("cupon") or {}).get("codigo"),
                                 s.get("premio_sellos"))
    if descuento:
        lineas.append(descuento)
    lineas.append(f"  pago: {pago}")
    if s["pago"] == "transferencia":
        lineas.append(f"  Cuando veas la plata en tu cuenta escribe: pagado {s['pedido_id']}")
    else:
        lineas.append(_cuando_sale(s["pedido_id"], recoge))
    _avisar(negocio, "\n".join(lineas),
            resumen=f"Nuevo pedido #{s['pedido_id']} de {s['nombre']} por {valor} ({config.NOMBRE_PAGO[s['pago']]})")


def pedido_pagado(negocio, pedido, tardio=False):
    """Pago aprobado (por Wompi o confirmado a mano por el dueño): ya se puede preparar y despachar."""
    lineas = [f"✅ [PEDIDO PAGADO #{pedido['id']}] {negocio['nombre']}  -> preparar y despachar"]
    if tardio:
        lineas.append("  OJO: el pago llegó con el pedido vencido, rechazado o cancelado. "
                      "Confirma con el cliente antes de despachar.")
    lineas += _lineas_pedido(pedido["nombre"], pedido["telefono"], pedido["zona"], pedido["direccion"],
                             pedido["ubicacion"], pedido["notas"], json.loads(pedido["items"]), negocio, pedido["para"],
                             pedido["km"])
    descuento = _linea_descuento(pedido["descuento"], pedido["cupon"], pedido["premio_sellos"])
    if descuento:
        lineas.append(descuento)
    lineas.append(f"  total: {plata(pedido['total'])}  ({config.NOMBRE_PAGO[pedido['metodo_pago']]})")
    lineas.append(_cuando_sale(pedido["id"], pedido["recoger"]))
    _avisar(negocio, "\n".join(lineas),
            resumen=f"Pedido #{pedido['id']} PAGADO de {pedido['nombre']} por {plata(pedido['total'])}")


def alerta_monto(negocio, pedido, monto_centavos):
    _avisar(negocio, f"⚠️ [ALERTA] {negocio['nombre']} pedido #{pedido['id']}: Wompi cobró "
                     f"{plata(monto_centavos / 100)} y el pedido vale {plata(pedido['total'])}. Revisar a mano.\n"
                     f"Si está bien escribe: pagado {pedido['id']}   — si no: rechazar {pedido['id']}",
            resumen=f"ALERTA pedido #{pedido['id']}: el monto pagado no coincide, revisar")


def comprobante_recibido(negocio, pedido, media_id):
    _avisar(negocio,
            f"🧾 [COMPROBANTE] {negocio['nombre']} pedido #{pedido['id']} cliente={pedido['nombre']} "
            f"tel={pedido['telefono']} valor={plata(pedido['total'])}\n"
            f"¡No te fíes de la captura! Revisa tu banco/Nequi y luego escribe: "
            f"pagado {pedido['id']}  o  rechazar {pedido['id']}",
            imagen=media_id,
            resumen=f"Comprobante de transferencia del pedido #{pedido['id']} por {plata(pedido['total'])}")


def datos_borrados(negocio, telefono, cantidad_pedidos):
    """Sin datos personales en el aviso: solo el teléfono enmascarado."""
    _avisar(negocio, f"🗑️ [DATOS BORRADOS] El cliente {whatsapp.telefono_oculto(telefono)} pidió borrar sus datos "
                     f"(Ley 1581). Se anonimizaron {cantidad_pedidos} pedido(s); las ventas del resumen no cambian.",
            resumen="Un cliente pidió borrar sus datos (Ley 1581)")


def persona_pedida(negocio, telefono, nombre, pedido_id):
    pedido = f" pedido #{pedido_id}" if pedido_id else ""
    _avisar(negocio, f"👤 [CLIENTE PIDE HABLAR] {negocio['nombre']} {nombre or 'cliente'} tel={telefono}{pedido}\n"
                     "Quiere hablar con una persona: llámalo o escríbele a ese número.",
            resumen=f"Un cliente pide hablar con una persona: {telefono}")


def ubicacion_recibida(negocio, pedido, ubicacion):
    _avisar(negocio, f"📍 [UBICACIÓN] pedido #{pedido['id']} de {pedido['nombre']}: {link_mapa(ubicacion)}",
            resumen=f"El cliente del pedido #{pedido['id']} mandó su ubicación")


def calificacion_baja(negocio, pedido_id, estrellas):
    """Solo las calificaciones de 1 a 3 llegan como aviso: el dueño se entera en privado y a tiempo."""
    _avisar(negocio, f"😟 [CALIFICACIÓN BAJA] El cliente del pedido #{pedido_id} calificó con {estrellas} de 5 "
                     "estrellas. Si deja un comentario, te lo paso. Escribe *pedidos* o llámalo para arreglarlo.",
            resumen=f"Calificación baja ({estrellas}/5) en el pedido #{pedido_id}")


def comentario_cliente(negocio, pedido_id, comentario):
    _avisar(negocio, f"💬 [COMENTARIO] Pedido #{pedido_id}: \"{comentario}\"",
            resumen=f"Comentario de un cliente sobre el pedido #{pedido_id}")


def fudo_fallo(negocio, pedido_id, motivo, dudoso):
    """Un pedido no pudo llegar a Fudo. El pedido NO se pierde: sigue en el panel y en este WhatsApp."""
    if dudoso:
        que_hacer = ("Revisa en Fudo si la venta quedó creada. En el panel: si está, toca *Ya está en Fudo*; "
                     "si no, toca *Reenviar a Fudo*.")
    else:
        que_hacer = "Arregla el problema y toca *Reenviar a Fudo* en el panel, o pásalo a Fudo a mano."
    _avisar(negocio, f"⚠️ [FUDO] El pedido #{pedido_id} no llegó a Fudo: {motivo}\n{que_hacer}",
            resumen=f"El pedido #{pedido_id} no llegó a Fudo: revisar")


def descuento_repetido(negocio, pedido):
    """Llegó un pago tardío con descuento, pero el cliente ya había vuelto a usar ese cupón o esos sellos."""
    _avisar(negocio, f"⚠️ [DESCUENTO REPETIDO] Pedido #{pedido['id']}: el cliente pagó tarde con un descuento "
                     f"de {plata(pedido['descuento'])} que ya había vuelto a usar en otro pedido. "
                     "Confirma con él antes de despachar (puedes cobrarle la diferencia).",
            resumen=f"Pedido #{pedido['id']}: descuento usado dos veces, revisar")


def recordar_programado(negocio, pedido):
    """Un pedido programado empieza pronto: hay que prepararlo."""
    items = ", ".join(texto_item(it) for it in json.loads(pedido["items"]))
    _avisar(negocio, f"⏰ [PROGRAMADO PRONTO] Pedido #{pedido['id']} de {pedido['nombre']} es para las "
                     f"{hora_local(negocio, pedido['para'])}: {items}. Empieza a prepararlo.",
            resumen=f"El pedido programado #{pedido['id']} es para dentro de poco")


def reporte_semanal(negocio, texto):
    _avisar(negocio, texto, resumen="Tu reporte semanal de ventas está listo: escribe reporte para verlo")
