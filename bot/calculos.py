"""CÁLCULOS: funciones pequeñas de dinero y carrito, sin base de datos ni mensajes.
Los precios SIEMPRE salen del menú actual del negocio: la sesión del cliente solo guarda números de producto,
cantidades e índices de adiciones, nunca precios. Así nadie puede "traer" un precio viejo o inventado."""
import math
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
    Solo cuentan índices que existen HOY en el menú (si el dueño borró una adición, desaparece sola).
    - Si el producto trae adiciones incluidas ("incluidas": 1 = el helado viene con 1 topping), las N más caras
      que eligió quedan en $0 y con "(incluido)" en el nombre.
    - Si el cliente aceptó un cambio por un ingrediente agotado ("con pollo desmechado en vez de carne
      desmechada"), va al final como una nota de $0: así la ven el dueño, la cocina y Fudo, sin tocar nada más."""
    item = negocio["menu"].get(num, {})
    adiciones = item.get("adiciones") or []
    indices = (s.get("extras") or {}).get(str(num)) or []
    elegidas = [dict(adiciones[i]) for i in indices if isinstance(i, int) and 0 <= i < len(adiciones)]
    incluidas = item.get("incluidas") or 0
    if isinstance(incluidas, int) and incluidas > 0:
        for a in sorted(elegidas, key=lambda a: a["precio"], reverse=True)[:incluidas]:
            a["precio"] = 0
            a["nombre"] += " (incluido)"
    cambio = (s.get("cambios") or {}).get(str(num))
    if isinstance(cambio, str) and cambio:
        elegidas.append({"nombre": cambio, "precio": 0})
    return elegidas


def sabores_elegidos(negocio, s, num):
    """Los sabores que el cliente eligió para el producto num (una bola cada uno, se pueden repetir).
    Solo valen si el producto los pide ("bolas") y cada sabor existe HOY en su lista: si el dueño cambió los
    sabores mientras el cliente elegía, no se guarda nada inventado."""
    item = negocio["menu"].get(num, {})
    bolas = item.get("bolas") or 0
    lista = (s.get("sabores") or {}).get(str(num)) or []
    if not bolas or len(lista) != bolas or any(x not in (item.get("sabores") or []) for x in lista):
        return []
    return list(lista)


def opciones_mitad(negocio, num):
    """Los productos que pueden ser la otra mitad de una pizza (mitad y mitad): los demás de SU categoría.
    Solo si el producto lo permite ("mitades": true). Lista de números de producto, en el orden del menú."""
    item = negocio["menu"].get(num, {})
    if not item.get("mitades") or not item.get("categoria"):
        return []
    return [n for n, otro in negocio["menu"].items()
            if n != num and otro.get("categoria") == item["categoria"] and otro.get("mitades")]


def mitad_elegida(negocio, s, num):
    """El número del producto que el cliente eligió como segunda mitad de num, o None (pizza entera).
    Solo vale si HOY sigue siendo una opción válida (el dueño pudo cambiar el menú mientras elegía)."""
    otra = (s.get("mitades") or {}).get(str(num))
    return otra if isinstance(otra, int) and otra in opciones_mitad(negocio, num) else None


def nombre_mitades(a, b):
    """("Hawaiana · Junior", "Pepperoni · Junior") -> "Hawaiana / Pepperoni · Junior"."""
    base_a, _, tam_a = a.partition(" · ")
    base_b, _, tam_b = b.partition(" · ")
    if tam_a and tam_a == tam_b:
        return f"{base_a} / {base_b} · {tam_a}"
    return f"{a} / {b}"


def precio_unidad(negocio, s, num):
    """Precio de una unidad del producto con sus adiciones. Una pizza mitad y mitad vale lo de la más cara."""
    base = negocio["menu"][num]["precio"]
    otra = mitad_elegida(negocio, s, num)
    if otra is not None:
        base = max(base, negocio["menu"][otra]["precio"])
    return base + sum(a["precio"] for a in extras_elegidos(negocio, s, num))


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


FACTOR_CALLES = 1.3   # la distancia en línea recta se multiplica por esto para parecerse a la de ir por las calles
POR_GPS = "gps"       # s["zona"] cuando el domicilio se cobra por distancia (la ubicación que mandó el cliente)


def leer_ubicacion(texto):
    """"4.653300,-74.083600" -> (4.6533, -74.0836), o None si no son coordenadas válidas."""
    try:
        lat, lon = (float(x) for x in str(texto).split(","))
    except (TypeError, ValueError):
        return None
    return (lat, lon) if -90 <= lat <= 90 and -180 <= lon <= 180 else None


def distancia_km(desde, hasta):
    """Kilómetros aproximados por calle entre dos puntos (lat, lon): la distancia en línea recta sobre la Tierra
    (fórmula del haversine) por FACTOR_CALLES, redondeada a una décima."""
    lat1, lon1, lat2, lon2 = map(math.radians, (*desde, *hasta))
    a = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return round(2 * 6371 * math.asin(math.sqrt(a)) * FACTOR_CALLES, 1)


def usa_gps(negocio):
    """¿El restaurante cobra el domicilio por distancia? (tiene su ubicación y al menos un precio por km)"""
    return bool(leer_ubicacion(negocio.get("ubicacion_local")) and negocio.get("tarifas_km"))


def tramo_km(negocio, km):
    """El precio que toca para esa distancia: el primer tramo cuyo "hasta" alcance. None si queda más lejos que el
    último tramo (no hay cobertura)."""
    for i, t in enumerate(sorted(negocio.get("tarifas_km") or [], key=lambda t: t["hasta"])):
        if km <= t["hasta"]:
            return {**t, "indice": i, "nombre": f"A {km:.1f} km".replace(".", ",")}
    return None


def zona_de(negocio, s):
    """La zona elegida, igual para barrio o para GPS: {"nombre", "costo", "minimo"}. None si ya no existe
    (el dueño la borró o cambió los precios por km y esa distancia quedó sin cobertura)."""
    if s.get("zona") == POR_GPS:
        return tramo_km(negocio, s.get("km", 0)) if usa_gps(negocio) else None
    return negocio["zonas"].get(s.get("zona"))


def domicilio(negocio, s):
    """Costo del domicilio. Si el cliente recoge en el local, es 0. El precio sale SIEMPRE de la tabla actual del
    dueño (por barrio o por km), nunca de algo que haya mandado el cliente."""
    if s.get("recoger"):
        return 0
    return zona_de(negocio, s)["costo"]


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
        sabores = sabores_elegidos(negocio, s, num)
        if sabores:
            it["sabores"] = sabores
        otra = mitad_elegida(negocio, s, num)
        if otra is not None:
            it["mitad"] = negocio["menu"][otra]["nombre"]
        extras = extras_elegidos(negocio, s, num)
        if extras:
            it["extras"] = extras
        if s.get("sugerido") == num:
            it["sugerido"] = True
        items.append(it)
    return items
