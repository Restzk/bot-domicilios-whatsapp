"""
INGREDIENTES AGOTADOS: cuando se acaba algo que llevan varios productos (no un producto entero).
El dueño escribe:
  agotado carne desmechada por pollo desmechado   los productos que llevan carne desmechada salen con pollo
  agotado tocineta                                los productos que llevan tocineta salen sin ella
  disponible carne desmechada                     volvió: todo sale normal otra vez
Y cuando un cliente elige uno de esos productos, el bot le cuenta el cambio y le pregunta si lo quiere así:
  "En el momento la carne desmechada se encuentra agotada🥺, por lo que actualmente la salchipapa ranchera está
   saliendo con pollo desmechado ☺️ ¿Deseas pedirla así?😋"

¿Cómo sabe el bot qué productos llevan el ingrediente? Por dos lados:
  1. La lista "ingredientes" de cada producto (se llena en el panel, columna Ingredientes).
  2. El nombre del producto: "Hamburguesa con tocineta" lleva tocineta aunque no tenga la lista llena.
Para quitar un producto ENTERO se sigue usando "agotado 3" (por número).
"""
import re
import unicodedata

from . import db

MAX_INGREDIENTE = 40   # "carne desmechada", "salsa de la casa"... nadie necesita más
ARTICULOS = ("el ", "la ", "los ", "las ")
# Palabras femeninas que no terminan en "a" (para decir "la carne ... agotada" y no "el carne ... agotado")
FEMENINAS = {"carne", "leche", "miel", "sal", "base", "nuez", "nueces", "masa", "crema", "salsa", "fresa", "papa",
             "mantequilla", "mayonesa", "mostaza", "arepa", "torta", "costilla", "pechuga", "lechuga", "cebolla"}
MASCULINAS_EN_A = {"dia", "día", "mapa", "tema", "maiz", "maíz", "pan"}
# Nombres de producto que son "la ..." en singular aunque terminen en s: "la salchibambinos", "la salchipapas"
FEMENINO_SINGULAR = ("salchi",)


def normalizar(texto):
    """"  Carne Desmechada " -> "carne desmechada"; "Jamón" -> "jamon". Para comparar sin importar cómo escriba."""
    sin_tildes = "".join(c for c in unicodedata.normalize("NFKD", str(texto)) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9ñ]+", " ", sin_tildes.lower()).split())


def limpiar(texto):
    """Lo que escribió el dueño, listo para guardar y mostrar: minúsculas, sin espacios de más ni "la" adelante."""
    texto = " ".join(str(texto).lower().split()).strip(" .,;:!¡?¿")
    for articulo in ARTICULOS:
        if texto.startswith(articulo):
            texto = texto[len(articulo):]
    return texto


def _lleva(item, ingrediente):
    """¿El producto lleva este ingrediente? Por su lista de ingredientes o porque aparece en su nombre
    (como palabras completas: "pan" no cuenta dentro de "panceta")."""
    buscado = normalizar(ingrediente)
    if not buscado:
        return False
    if any(normalizar(i) == buscado for i in item.get("ingredientes") or []):
        return True
    return f" {buscado} " in f" {normalizar(item['nombre'])} "


def productos_con(negocio, ingrediente):
    """Los números de los productos del menú que llevan el ingrediente."""
    return [num for num, item in negocio["menu"].items() if _lleva(item, ingrediente)]


def cambios_de(negocio, num, agotados):
    """Los ingredientes agotados que lleva el producto num: [(ingrediente, reemplazo o None)]."""
    item = negocio["menu"].get(num)
    if item is None:
        return []
    return [(ing, reemplazo) for ing, reemplazo in agotados.items() if _lleva(item, ing)]


def _es_femenino(palabras):
    primera = normalizar(palabras).split(" ")[0] if normalizar(palabras) else ""
    if primera.startswith(FEMENINO_SINGULAR):
        return True
    singular = primera[:-1] if primera.endswith("s") and len(primera) > 3 else primera
    if primera in MASCULINAS_EN_A or singular in MASCULINAS_EN_A:
        return False
    return (primera in FEMENINAS or singular in FEMENINAS or singular.endswith("a")
            or singular.endswith(("cion", "sion", "dad")))


def _es_plural(palabras):
    primera = normalizar(palabras).split(" ")[0] if normalizar(palabras) else ""
    return primera.endswith("s") and len(primera) > 3 and not primera.startswith(FEMENINO_SINGULAR)


def _articulo(palabras):
    femenino, plural = _es_femenino(palabras), _es_plural(palabras)
    return {(False, False): "el", (True, False): "la", (False, True): "los", (True, True): "las"}[(femenino, plural)]


def _terminacion(palabras):
    """"a", "o", "as" u "os" según el género y el número: agotad-a, pedirl-o..."""
    return ("a" if _es_femenino(palabras) else "o") + ("s" if _es_plural(palabras) else "")


def descripcion_del_cambio(cambios):
    """[("carne desmechada", "pollo desmechado")] -> "con pollo desmechado en vez de carne desmechada".
    Es la nota que acompaña al producto en el pedido (la ve el dueño, la cocina y Fudo)."""
    partes = [f"con {r} en vez de {i}" if r else f"sin {i}" for i, r in cambios]
    return "; ".join(partes)


def mensaje_al_cliente(negocio, num, cambios):
    """El aviso cuando el cliente elige un producto que lleva algo agotado, con la pregunta de si lo quiere así."""
    nombre = negocio["menu"][num]["nombre"]
    agotados = " y ".join(f"{_articulo(i)} {i}" for i, _ in cambios)
    # Si se acabaron dos cosas, "agotadas"/"agotados"; si es una, concuerda con esa
    if len(cambios) > 1:
        verbo, estado = "se encuentran", "agotadas" if all(_es_femenino(i) for i, _ in cambios) else "agotados"
    else:
        verbo, estado = ("se encuentran" if _es_plural(cambios[0][0]) else "se encuentra"), "agotad" + _terminacion(cambios[0][0])
    sale = ", ".join(f"con {r}" if r else f"sin {i}" for i, r in cambios)
    articulo = _articulo(nombre)
    esta = "están" if _es_plural(nombre) else "está"
    return (f"En el momento {agotados} {verbo} {estado}🥺, por lo que actualmente {articulo} {nombre.lower()} "
            f"{esta} saliendo {sale} ☺️ ¿Deseas pedirl{_terminacion(nombre)} así?😋\n\n"
            "1. Sí, así está bien\n2. No, gracias")


def marcar(negocio_id, negocio, ingrediente, reemplazo):
    """El dueño escribió "agotado <ingrediente> [por <reemplazo>]". Devuelve el texto de respuesta."""
    ingrediente, reemplazo = limpiar(ingrediente), (limpiar(reemplazo) if reemplazo else None)
    if not 2 <= len(ingrediente) <= MAX_INGREDIENTE or (reemplazo is not None and not 2 <= len(reemplazo) <= MAX_INGREDIENTE):
        return f"Escribe el ingrediente (y el reemplazo) con 2 a {MAX_INGREDIENTE} letras. Ej: *agotado carne desmechada por pollo desmechado*"
    if normalizar(ingrediente) == normalizar(reemplazo or ""):
        return "El reemplazo tiene que ser distinto al ingrediente que se acabó 🙂"
    from .flujo import ENLACE  # aquí y no arriba: flujo también usa este módulo
    if ENLACE.search(ingrediente) or (reemplazo and ENLACE.search(reemplazo)):
        return "🔒 Sin enlaces, por favor: este texto lo leen tus clientes."
    productos = productos_con(negocio, ingrediente)
    if not productos:
        return (f"No encontré productos que lleven *{ingrediente}* 🤔 Revisa cómo está escrito, o agrégalo en la "
                "columna *Ingredientes* del menú en el panel. Para quitar un producto entero usa *agotado <número>*.")
    # Si ya estaba (quizás escrito con o sin tilde), se cambia ese mismo
    for guardado in db.ingredientes_agotados(negocio_id):
        if normalizar(guardado) == normalizar(ingrediente):
            ingrediente = guardado
    if not db.marcar_ingrediente_agotado(negocio_id, ingrediente, reemplazo):
        return f"Ya tienes {db.MAX_INGREDIENTES_AGOTADOS} ingredientes agotados. Marca alguno como *disponible* primero."
    nombres = "\n".join(f"• {negocio['menu'][n]['nombre']}" for n in productos)
    como = f"con *{reemplazo}*" if reemplazo else f"sin *{ingrediente}*"
    return (f"🥺 Listo: *{ingrediente}* agotad{_terminacion(ingrediente)}. Estos productos salen {como}, y antes de "
            f"pedirlos le pregunto al cliente si los quiere así:\n{nombres}\n\n"
            f"Escribe *disponible {ingrediente}* cuando vuelva a haber.")


def quitar(negocio_id, ingrediente):
    """El dueño escribió "disponible <ingrediente>". Devuelve el texto de respuesta."""
    ingrediente = limpiar(ingrediente)
    quitados = [g for g in db.ingredientes_agotados(negocio_id) if normalizar(g) == normalizar(ingrediente)]
    for guardado in quitados:
        db.quitar_ingrediente_agotado(negocio_id, guardado)
    if not quitados:
        return f"*{ingrediente}* no estaba marcado como agotado. Escribe *menu* para ver lo que está agotado."
    return f"✅ Volvió *{quitados[0]}*: los productos salen normal otra vez."


def texto_para_el_dueno(negocio_id):
    """Las líneas de ingredientes agotados para el comando "menu" ("" si no hay)."""
    agotados = db.ingredientes_agotados(negocio_id)
    if not agotados:
        return ""
    lineas = [f"• {i} → {'sale con ' + r if r else 'sale sin ese ingrediente'}" for i, r in agotados.items()]
    return "\n\n🥺 *Ingredientes agotados*\n" + "\n".join(lineas)
