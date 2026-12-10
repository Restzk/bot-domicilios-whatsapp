"""
NEGOCIOS: la configuración de cada restaurante vive en la base de datos (tabla "negocios"), no en el código.
Así se agrega un restaurante con `python admin.py nuevo ...` y el dueño cambia menú, precios, zonas y
horario desde el panel web, sin volver a publicar el bot.

- La primera vez que arranca, si la tabla está vacía, se copian los negocios de ejemplo de config.py.
- Las LLAVES SECRETAS (Wompi) nunca se guardan en la base: se leen de variables de entorno con el
  prefijo de cada negocio, p. ej. DONMARIO_WOMPI_PUBLIC, DONMARIO_WOMPI_INTEGRITY, DONMARIO_WOMPI_EVENTS.
- El resto del código sigue usando config.NEGOCIOS[negocio_id]: este módulo lo llena desde la base y lo
  mantiene al día (refrescar) cuando otro proceso, como el panel, guarda cambios.
"""
import copy
import json
import os
from datetime import datetime, timezone

from . import config, db

LLAVES_WOMPI = {"public_key": "WOMPI_PUBLIC", "integrity_secret": "WOMPI_INTEGRITY", "events_secret": "WOMPI_EVENTS"}
_version = None  # la fecha del último cambio que este proceso ya cargó


def prefijo_por_defecto(negocio_id):
    """"pizzeria-el-sol" -> "PIZZERIA_EL_SOL" (para los nombres de sus variables de entorno)."""
    return "".join(c if c.isalnum() else "_" for c in negocio_id.upper())


def a_json(negocio):
    """El negocio sin llaves secretas, listo para guardar."""
    datos = copy.deepcopy(negocio)
    link = datos.get("pagos", {}).get("link")
    if isinstance(link, dict):
        datos["pagos"]["link"] = {"minutos_expira": link.get("minutos_expira", 30)}
    return json.dumps(datos, ensure_ascii=False)


def desde_json(texto):
    """JSON convierte las llaves numéricas en texto ({1: ...} -> {"1": ...}) y las tuplas en listas; aquí se
    devuelven a su forma original. Las llaves de Wompi se agregan desde las variables de entorno."""
    n = json.loads(texto)
    n["menu"] = {int(k): v for k, v in n.get("menu", {}).items()}
    validar_menu(n["menu"])
    n["zonas"] = {int(k): v for k, v in n.get("zonas", {}).items()}
    n["horario"] = {int(k): tuple(v) for k, v in n.get("horario", {}).items()}
    link = n.setdefault("pagos", {}).get("link")
    if isinstance(link, dict):
        prefijo = n.get("prefijo_env", "")
        for campo, sufijo in LLAVES_WOMPI.items():
            link[campo] = os.environ.get(f"{prefijo}_{sufijo}")
    return n


def _nueva_version():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def cargar():
    """Llena config.NEGOCIOS desde la base. Si la base no tiene negocios, primero copia los de config.py."""
    global _version
    filas, _version = db.negocios_guardados()
    if not filas:
        for nid, n in config.NEGOCIOS.items():
            n.setdefault("prefijo_env", prefijo_por_defecto(nid))
            db.guardar_negocio(nid, a_json(n), _nueva_version())
        filas, _version = db.negocios_guardados()
    # Se actualiza el mismo diccionario (todos los módulos que lo importaron ven el cambio) SIN vaciarlo antes:
    # con varios hilos, un mensaje que llegara justo entre un clear() y un update() no encontraría su negocio.
    nuevos = {nid: desde_json(datos) for nid, datos in filas}
    config.NEGOCIOS.update(nuevos)
    for nid in [n for n in config.NEGOCIOS if n not in nuevos]:
        config.NEGOCIOS.pop(nid, None)


def refrescar():
    """Vuelve a cargar si otro proceso guardó cambios (una consulta pequeña por petición)."""
    if db.version_negocios() != _version:
        cargar()


def guardar(negocio_id, negocio):
    """Guarda (o crea) un negocio y lo aplica de inmediato en este proceso."""
    global _version
    nuevo = desde_json(a_json(negocio))  # valida el menú antes de tocar la base: si falla, no se guarda nada
    _version = _nueva_version()
    db.guardar_negocio(negocio_id, a_json(negocio), _version)
    config.NEGOCIOS[negocio_id] = nuevo


def _es_entero(valor):
    return isinstance(valor, int) and not isinstance(valor, bool)


def validar_menu(menu):
    """Revisa los precios del menú; lanza ValueError si alguno es inválido."""
    for pid, producto in menu.items():
        nombre = producto.get("nombre", pid)
        precio = producto.get("precio")
        if not _es_entero(precio) or precio < 1:
            raise ValueError(
                f"El producto '{nombre}' tiene un precio inválido ({precio!r}): "
                "debe ser un entero mayor o igual a 1.")
        for adicion in producto.get("adiciones", []):
            precio_ad = adicion.get("precio")
            if not _es_entero(precio_ad) or precio_ad < 0:
                raise ValueError(
                    f"La adición '{adicion.get('nombre')}' del producto '{nombre}' "
                    f"tiene un precio inválido ({precio_ad!r}): "
                    "debe ser un entero mayor o igual a 0.")


def plantilla(nombre, negocio_id):
    """Un negocio nuevo con datos de ejemplo para que el dueño los cambie desde el panel."""
    return {
        "nombre": nombre,
        "emoji": "🍽️",
        "phone_id": "",
        "dueno_telefono": None,
        "telefono_local": None,
        "tiempo_entrega": config.TIEMPO_ENTREGA,
        "plantilla_aviso": None,
        "plantilla_idioma": "es",
        "zona_horaria": "America/Bogota",
        "politica_datos": None,
        "prefijo_env": prefijo_por_defecto(negocio_id),
        "menu": {1: {"nombre": "Producto de ejemplo", "precio": 10000}},
        "horario": {d: ("11:00", "22:00") for d in range(7)},
        "zonas": {1: {"nombre": "Centro", "costo": 3000, "minimo": 15000}},
        "pagos": {"efectivo": True, "link": {"minutos_expira": 30}},
    }
