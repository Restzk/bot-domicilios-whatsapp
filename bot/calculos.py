"""CÁLCULOS: funciones pequeñas de dinero y carrito, sin base de datos ni mensajes."""
import re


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


def subtotal(negocio, s):
    """Suma de los productos del carrito (sin domicilio)."""
    return sum(negocio["menu"][n]["precio"] * c for n, c in s["carrito"].items())


def total(negocio, s):
    """Subtotal + costo de domicilio de la zona elegida."""
    return subtotal(negocio, s) + negocio["zonas"][s["zona"]]["costo"]
