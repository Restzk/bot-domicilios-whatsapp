"""CÁLCULOS: funciones pequeñas de dinero y carrito, sin base de datos ni mensajes."""
import re


def plata(n):
    """28000 -> '$28.000'"""
    return "$" + f"{n:,.0f}".replace(",", ".")


def leer_valor(texto):
    """'100000', '100.000', '$100.000' o '100 mil' -> 100000. Devuelve None si no hay número."""
    digitos = re.sub(r"\D", "", texto)
    if not digitos:
        return None
    valor = int(digitos)
    if "mil" in texto.lower() and valor < 1000:
        valor *= 1000
    return valor


def subtotal(negocio, s):
    """Suma de los productos del carrito (sin domicilio)."""
    return sum(negocio["menu"][n]["precio"] * c for n, c in s["carrito"].items())


def total(negocio, s):
    """Subtotal + costo de domicilio de la zona elegida."""
    return subtotal(negocio, s) + negocio["zonas"][s["zona"]]["costo"]
