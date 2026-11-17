"""CÁLCULOS: funciones pequeñas de dinero y carrito, sin base de datos ni mensajes.
Los precios SIEMPRE salen del menú actual del negocio: la sesión del cliente solo guarda números de producto,
cantidades e índices de adiciones, nunca precios. Así nadie puede "traer" un precio viejo o inventado."""
import re

MAX_DESCUENTO_PORCENTAJE = 50  # un cupón nunca descuenta más de la mitad de los productos


def plata(n):
    """28000 -> '$28.000'"""
    return "$" + f"{n:,.0f}".replace(",", ".")


def leer_valor(texto):
    """'100000', '100.000', '$100.000' o '100 mil' -> 100000. Devuelve None si no hay número.
    Solo toma el PRIMER número: "50 o 100 mil" no se convierte en 50.100.000, ni "$100.000,50" en 10.000.050."""
    m = re.search(r"\d{1,3}(?:[.,]\d{3})+(?!\d)|\d+", texto)  # con separadores de miles, o dígitos seguidos
    if not m:
        return None
    valor = int(re.sub(r"\D", "", m.group()))
    if "mil" in texto.lower() and valor < 1000:
        valor *= 1000
    return valor


def extras_elegidos(negocio, s, num):
    """Las adiciones que el cliente eligió para el producto num: [{"nombre", "precio"}].
    Solo cuentan índices que existen HOY en el menú (si el dueño borró una adición, desaparece sola)."""
    adiciones = negocio["menu"].get(num, {}).get("adiciones") or []
    indices = (s.get("extras") or {}).get(str(num)) or []
    return [adiciones[i] for i in indices if isinstance(i, int) and 0 <= i < len(adiciones)]


def precio_unidad(negocio, s, num):
    """Precio de una unidad del producto con sus adiciones."""
    return negocio["menu"][num]["precio"] + sum(a["precio"] for a in extras_elegidos(negocio, s, num))


def subtotal(negocio, s):
    """Suma de los productos del carrito con sus adiciones (sin domicilio ni descuentos)."""
    return sum(precio_unidad(negocio, s, n) * c for n, c in s["carrito"].items())


def descuento_cupon(sub, cupon):
    """Cuánto descuenta un cupón sobre el subtotal. Nunca más que el subtotal, ni más del 50 %."""
    if not cupon:
        return 0
    if cupon["tipo"] == "porcentaje":
        porcentaje = max(0, min(int(cupon["valor"]), MAX_DESCUENTO_PORCENTAJE))
        return sub * porcentaje // 100
    return max(0, min(int(cupon["valor"]), sub))


def domicilio(negocio, s):
    """Costo del domicilio. Si el cliente recoge en el local, es 0."""
    if s.get("recoger"):
        return 0
    return negocio["zonas"][s["zona"]]["costo"]


def descuento(negocio, s):
    """Todo lo que se descuenta: el domicilio gratis por sellos + el cupón."""
    gratis = domicilio(negocio, s) if s.get("premio_sellos") else 0
    return gratis + descuento_cupon(subtotal(negocio, s), s.get("cupon"))


def total(negocio, s):
    """Subtotal + costo de domicilio - descuentos. Nunca negativo."""
    return max(0, subtotal(negocio, s) + domicilio(negocio, s) - descuento(negocio, s))


def items_del_carrito(negocio, s):
    """Lo que se guarda del pedido: número, nombre, cantidad, precio de una unidad (ya con adiciones),
    adiciones y si fue la sugerencia aceptada (para medir cuánto se vendió de más gracias al bot)."""
    items = []
    for num, cant in s["carrito"].items():
        it = {"num": num, "nombre": negocio["menu"][num]["nombre"], "cantidad": cant,
              "precio": precio_unidad(negocio, s, num)}
        extras = extras_elegidos(negocio, s, num)
        if extras:
            it["extras"] = extras
        if s.get("sugerido") == num:
            it["sugerido"] = True
        items.append(it)
    return items
