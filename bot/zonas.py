"""
ZONAS: a dónde se entrega AHORA y cuánto cuesta.
- Por barrio: las zonas de siempre, cada una con su precio, su pedido mínimo y (opcional) su horario de entrega.
- Por distancia: si el restaurante puso su ubicación y precios por km, el cliente manda su ubicación de WhatsApp
  y se le cobra según qué tan lejos está (ver calculos.tramo_km).
- Cierres del dueño: "cerrar zona 3", "cerrar zona 3 hasta 22:00" o "limite 4 km" (tabla "cierres").
Todo se revisa dos veces: al elegir la zona y al confirmar el pedido (la zona pudo cerrarse mientras pedía).
Si el pedido es programado, se revisa a la hora para la que es, no la de ahora.
"""
import difflib
import re
import unicodedata
from datetime import datetime, timedelta, timezone

from . import db
from .calculos import POR_GPS, plata, tramo_km, usa_gps
from .whatsapp import MAX_FILAS, ConLista, fila

HORA = "%H:%M"
MUCHAS_ZONAS = 10     # con más barrios que esto, no se muestra la lista entera: el cliente busca o elige por letra
POR_PAGINA = MAX_FILAS - 2   # barrios por lista (quedan 2 filas: "Ver más" y "Otras letras")
MAX_GRUPOS = 9        # grupos de letras en la lista "Ver barrios"


# ---------------------------------------------------------------- buscador de barrios
def normalizar(texto):
    """"San Fernándo " -> "san fernando": sin tildes, minúsculas y sin signos, para buscar sin importar cómo escriba."""
    sin_tildes = "".join(c for c in unicodedata.normalize("NFKD", str(texto)) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", sin_tildes.lower()).split())


def muchas(negocio):
    return len(negocio["zonas"]) > MUCHAS_ZONAS


def ordenadas(negocio):
    """[(número, zona)] en orden alfabético por nombre."""
    return sorted(negocio["zonas"].items(), key=lambda par: normalizar(par[1]["nombre"]))


def buscar(negocio, consulta):
    """Los números de los barrios que coinciden con lo que escribió, en orden alfabético. Si el nombre coincide
    exacto, solo ese. Si no, los que tienen una palabra que empieza así ("san fer"), y luego los que lo contienen."""
    q = normalizar(consulta)
    if len(q) < 2:
        return []
    exactas, empiezan, contienen = [], [], []
    for num, z in ordenadas(negocio):
        nombre = normalizar(z["nombre"])
        if nombre == q:
            exactas.append(num)
        elif nombre.startswith(q) or any(p.startswith(q) for p in nombre.split()) or \
                all(any(p.startswith(w) for p in nombre.split()) for w in q.split()):
            empiezan.append(num)
        elif q in nombre:
            contienen.append(num)
    return exactas or empiezan + contienen


def parecidas(negocio, consulta, cuantas=5):
    """Si no encontró nada (p. ej. escribió mal), los barrios con el nombre más parecido."""
    nombres = {normalizar(z["nombre"]): num for num, z in ordenadas(negocio)}
    cerca = difflib.get_close_matches(normalizar(consulta), list(nombres), n=cuantas, cutoff=0.6)
    return [nombres[c] for c in cerca]


def grupos(negocio):
    """Los barrios por letra inicial, en grupos de tamaño parecido para que quepan en una lista:
    [("A – B", [números...]), ("C", [...]), ...]. Los que empiezan con número van primero ("20 de Julio")."""
    por_letra = {}
    for num, z in ordenadas(negocio):
        letra = normalizar(z["nombre"])[:1].upper() or "#"
        por_letra.setdefault("#" if letra.isdigit() else letra, []).append(num)
    objetivo = -(-len(negocio["zonas"]) // MAX_GRUPOS)  # tamaño ideal de cada grupo
    while True:  # si una letra muy grande parte mal los grupos y no caben en una lista, se agrandan un poco
        resultado, actual, letras = [], [], []
        for letra, nums in por_letra.items():
            if actual and len(actual) + len(nums) > objetivo:
                resultado.append((letras, actual))
                actual, letras = [], []
            actual = actual + nums
            letras.append(letra)
        if actual:
            resultado.append((letras, actual))
        if len(resultado) <= MAX_FILAS:
            break
        objetivo += 1
    nombre = {"#": "Números"}
    return [(nombre.get(l[0], l[0]) if len(l) == 1 else f"{nombre.get(l[0], l[0])} – {l[-1]}", nums)
            for l, nums in resultado]


def _linea_y_fila(negocio_id, negocio, num, momento, cierres):
    z = negocio["zonas"][num]
    abierta, motivo = disponible(negocio_id, negocio, num, momento, cierres=cierres)
    if abierta:
        return (f"{num}. {z['nombre']} - domicilio {plata(z['costo'])}",
                fila(f"lista:zona:{num}", z["nombre"], f"Domicilio {plata(z['costo'])}"))
    return (f"{num}. ~{z['nombre']}~ - no disponible: {motivo}",
            fila(f"lista:zona:{num}", z["nombre"], f"🚫 No disponible: {motivo}"))


def lista_de_barrios(negocio_id, negocio, nums, momento, titulo, pagina=1, prefijo=None):
    """Una lista para tocar con esos barrios. Con "prefijo" se pagina ("Ver más"); sin él, se muestran los primeros
    y se le pide escribir más letras. Siempre queda la fila "🔤 Ver por letras"."""
    cierres = db.cierres_vigentes(negocio_id)
    pares = [_linea_y_fila(negocio_id, negocio, num, momento, cierres) for num in nums]
    fijas = [fila("lista:barrios", "🔤 Ver por letras", "Todos los barrios en orden alfabético")]
    if prefijo:
        paginas = max(1, -(-len(pares) // POR_PAGINA))
        pagina = (pagina - 1) % paginas + 1
        visibles = pares[(pagina - 1) * POR_PAGINA:pagina * POR_PAGINA]
        filas = [f for _, f in visibles]
        if paginas > 1:
            filas.append(fila(f"{prefijo}:{pagina % paginas + 1}", "➡️ Ver más", f"Página {pagina} de {paginas}"))
    else:
        visibles = pares[:POR_PAGINA]
        filas = [f for _, f in visibles]
        if len(pares) > POR_PAGINA:
            titulo += f"\n(Son {len(pares)}: escribe más letras para encontrar el tuyo más rápido.)"
    texto = "\n".join([titulo, ""] + [linea for linea, _ in visibles] + ["", "Escribe el *número* o el *nombre* de tu barrio."])
    return ConLista(texto, f"{titulo}\nToca *Ver barrios* y elige el tuyo.", filas + fijas, boton="Ver barrios")


def lista_de_grupos(negocio, encabezado):
    """La lista "Ver barrios": un grupo por letras (A – B, C, ...)."""
    filas = [fila(f"lista:barrios:{i}", etiqueta, f"{len(nums)} barrios") for i, (etiqueta, nums)
             in enumerate(grupos(negocio), start=1)][:MAX_FILAS]
    cuerpo = encabezado if "Ver barrios" in encabezado else f"{encabezado}\n\nO toca *Ver barrios* para verlos por letra."
    return ConLista(encabezado, cuerpo, filas, boton="Ver barrios")


def lista_de_grupo(negocio_id, negocio, indice, momento, pagina=1):
    """Los barrios de un grupo de letras, en orden alfabético (con "Ver más" si no caben)."""
    todos = grupos(negocio)
    if not 1 <= indice <= len(todos):
        return None
    etiqueta, nums = todos[indice - 1]
    return lista_de_barrios(negocio_id, negocio, nums, momento, f"🔤 Barrios con {etiqueta}:", pagina,
                            prefijo=f"lista:barrios:{indice}")


def en_rango(rango, momento):
    """¿La hora de "momento" está dentro de ("11:00", "21:00")? Admite rangos que pasan la medianoche
    ("22:00", "02:00"). Si abre y cierra a la misma hora, es todo el día."""
    desde, hasta = rango
    hora = momento.strftime(HORA)
    if desde == hasta:
        return True
    if desde < hasta:
        return desde <= hora < hasta
    return hora >= desde or hora < hasta


def _hora_de(utc_iso, momento):
    """"2026-11-18T03:00:00+00:00" -> "10:00 p. m." en la hora del negocio (la de "momento")."""
    local = datetime.fromisoformat(utc_iso).astimezone(momento.tzinfo)
    return local.strftime("%I:%M").lstrip("0") + (" a. m." if local.hour < 12 else " p. m.")


def disponible(negocio_id, negocio, zona, momento, km=None, cierres=None):
    """(True, "") si se puede entregar ahí a esa hora, o (False, el porqué en palabras del cliente).
    zona: el número del barrio, o POR_GPS con los km."""
    cierres = db.cierres_vigentes(negocio_id) if cierres is None else cierres
    if zona == POR_GPS:
        tramo = tramo_km(negocio, km) if usa_gps(negocio) else None
        if tramo is None:
            maximo = max((t["hasta"] for t in negocio.get("tarifas_km") or []), default=0)
            return False, f"estás a {km_texto(km)} y solo llegamos hasta {km_texto(maximo)}"
        limite = cierres.get("limite_km")
        if limite and km > limite["valor"]:
            hasta = f" (hasta las {_hora_de(limite['hasta'], momento)})" if limite["hasta"] else ""
            return False, f"por ahora solo entregamos hasta {km_texto(limite['valor'])}{hasta}"
        rango = tramo.get("horario")
    else:
        datos = negocio["zonas"].get(zona)
        if datos is None:
            return False, "esa zona ya no existe"
        cierre = cierres.get(f"zona:{zona}")
        if cierre:
            hasta = f" hasta las {_hora_de(cierre['hasta'], momento)}" if cierre["hasta"] else " por ahora"
            return False, f"no estamos enviando ahí{hasta}"
        rango = datos.get("horario")
    if rango and not en_rango(rango, momento):
        if rango[0] == "00:00":  # horario que solo dice hasta qué hora (ej: los barrios que se cierran a las 9 p. m.)
            return False, f"ahí entregamos solo hasta las {rango[1]}"
        return False, f"ahí solo entregamos de {rango[0]} a {rango[1]}"
    return True, ""


def km_texto(km):
    return f"{km:.1f} km".replace(".", ",").replace(",0 km", " km")


def texto_zonas(negocio_id, negocio, momento, con_recoger=False):
    """La pregunta "¿a qué zona va?", con las zonas cerradas tachadas y el porqué. Con muchos barrios no se manda
    la lista entera (sería larguísima): se le pide escribir el nombre, o tocar "Ver barrios" para verlos por letra."""
    if muchas(negocio):
        lineas = ["📍 ¿En qué barrio estás?", "",
                  "Escribe el *nombre* de tu barrio (o una parte, ej: _san fer_). O toca *Ver barrios* para verlos "
                  "en orden alfabético."]
        if usa_gps(negocio):
            lineas.append("📎 También puedes mandar tu *Ubicación* y calculamos el domicilio por distancia.")
        if con_recoger:
            lineas.append("🏃 O escribe *recoger* para recogerlo en el local, sin domicilio.")
        return lista_de_grupos(negocio, "\n".join(lineas))
    cierres = db.cierres_vigentes(negocio_id)
    lineas = ["📍 ¿A qué zona va el domicilio?", ""]
    if usa_gps(negocio):
        lineas += ["📎 Toca el clip y manda tu *Ubicación*: calculamos el domicilio según la distancia.",
                   "O elige tu barrio:", ""]
    for num, z in negocio["zonas"].items():
        abierta, motivo = disponible(negocio_id, negocio, num, momento, cierres=cierres)
        if abierta:
            lineas.append(f"{num}. {z['nombre']} - domicilio {plata(z['costo'])} (pedido mínimo {plata(z['minimo'])})")
        else:
            lineas.append(f"{num}. ~{z['nombre']}~ - no disponible: {motivo}")
    lineas += ["", "Escribe el *número* de tu zona."]
    if con_recoger:
        lineas.append("🏃 O escribe *recoger* para recogerlo en el local, sin domicilio.")
    return "\n".join(lineas)


def proxima_hora(texto, momento):
    """"22:00" o "10 pm" -> la próxima vez que sea esa hora (hoy, o mañana si ya pasó), en UTC. None si no es hora."""
    m = re.fullmatch(r"([0-9]{1,2})(?:[:.]([0-9]{2}))? *(am|pm|a\.? ?m\.?|p\.? ?m\.?)?", texto.strip().lower())
    if not m:
        return None
    hora, minuto, ampm = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ampm:
        if not 1 <= hora <= 12:
            return None
        hora = hora % 12 + (12 if ampm.startswith("p") else 0)
    if hora > 23 or minuto > 59:
        return None
    destino = momento.replace(hour=hora, minute=minuto, second=0, microsecond=0)
    if destino <= momento:
        destino += timedelta(days=1)
    return destino.astimezone(timezone.utc).isoformat(timespec="seconds")
