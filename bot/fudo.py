"""
FUDO: cuando un pedido queda pagado, se crea solo como venta en Fudo (el sistema de caja del restaurante), para que
los meseros no tengan que volver a digitarlo.

Cómo funciona, paso a paso:
1. Cuando un pedido queda pagado (Wompi lo aprueba, o el dueño confirma una transferencia), el bot lo deja en la
   "bandeja de salida" (tabla fudo_envios) ANTES de hablar con Fudo. Así, si Fudo está caído o el servidor se
   reinicia, el pedido no se pierde: se reintenta solo.
2. Un trabajador en segundo plano toma los envíos pendientes (uno a la vez por restaurante) y los manda a Fudo.
3. Si Fudo responde bien, queda ENVIADO con el número de venta de Fudo. Si Fudo está saturado o caído, se
   reintenta cada vez más espaciado. Si Fudo lo rechaza (por ejemplo, un producto sin código de Fudo), queda en
   ERROR y se le avisa al dueño. Si la conexión se corta DESPUÉS de mandarlo, no se sabe si quedó creado: queda
   DUDOSO y NO se reintenta solo, porque se duplicaría la venta; el dueño revisa Fudo y decide.

Llaves: cada restaurante pone en el servidor {PREFIJO}_FUDO_KEY y {PREFIJO}_FUDO_SECRET (igual que las de Wompi).
Nunca se guardan en la base ni se muestran en el panel. Fudo las da en Administración > Usuarios (Plan Pro).
El token de Fudo dura 24 horas y se guarda solo en la memoria del proceso.

OJO, LÍMITE CONOCIDO: la documentación pública de Fudo (https://api.fu.do/v1alpha1/openapi.yml) explica cómo
agregar productos a una venta, pero NO cómo abrir una venta nueva. La spec menciona "atomic:operations" (la
extensión de JSON:API que crea varias cosas en una sola petición), y eso es lo que se usa aquí, con la ruta
configurable en FUDO_RUTA_OPERACIONES. Antes de activarlo con un restaurante real hay que confirmarlo con Fudo
(soporte@fu.do) y probarlo con: python admin.py fudo <negocio>.
"""
import hashlib
import json
import logging
import os
import threading
import time
import uuid

import requests

from . import cola, config, db, notificaciones, textos
from .calculos import plata

log = logging.getLogger("domicilios")
URL_AUTH = "https://auth.fu.do/api"
URL_API = os.environ.get("FUDO_URL_API", "https://api.fu.do/v1alpha1")
RUTA_OPERACIONES = os.environ.get("FUDO_RUTA_OPERACIONES", "/operations")
TIPO_JSONAPI = "application/vnd.api+json"
TIPO_ATOMICO = 'application/vnd.api+json; ext="https://jsonapi.org/ext/atomic"'
TIEMPO_ESPERA = (5, 20)        # segundos: (para conectar, para recibir la respuesta)
MAX_INTENTOS = 8               # después de esto queda en ERROR y se avisa al dueño
ESPERA_MAXIMA = 30 * 60        # segundos entre reintentos, como mucho
MAX_COMENTARIO = 255           # lo que acepta Fudo en "comment"
MAX_NOMBRE = 90                # lo que acepta Fudo en "customerName"
LID_VENTA = "1"                # id local de la venta dentro de la misma petición (Fudo usa números)

_tokens = {}                   # negocio_id -> (token, vence_en_segundos_epoch)
_candado = threading.Lock()


def _candado_nuevo_tras_fork():
    """Si otro hilo tenía el candado en el instante del fork, el hijo lo heredaría cerrado para siempre."""
    global _candado
    _candado = threading.Lock()


if hasattr(os, "register_at_fork"):  # solo existe en Linux/Mac; Windows no hace fork
    os.register_at_fork(after_in_child=_candado_nuevo_tras_fork)


class ErrorFudo(Exception):
    """reintentar: vale la pena volver a intentar (Fudo saturado o caído).
    dudoso: se cortó DESPUÉS de mandar; pudo quedar creado en Fudo (no se reintenta solo)."""
    def __init__(self, mensaje, reintentar=False, dudoso=False, espera=None):
        super().__init__(mensaje)
        self.reintentar, self.dudoso, self.espera = reintentar, dudoso, espera


# ---------------------------------------------------------------- configuración
def credenciales(negocio):
    prefijo = negocio.get("prefijo_env", "")
    return os.environ.get(f"{prefijo}_FUDO_KEY"), os.environ.get(f"{prefijo}_FUDO_SECRET")


def llaves_puestas(negocio):
    return all(credenciales(negocio))


def activo(negocio):
    """Fudo está prendido para este restaurante (en el panel) y sus llaves están en el servidor."""
    return bool((negocio.get("fudo") or {}).get("activo")) and llaves_puestas(negocio)


# ---------------------------------------------------------------- hablar con Fudo
def _token(negocio_id, negocio, renovar=False):
    """El token se pide una vez y se reusa hasta 5 minutos antes de vencer (dura 24 h)."""
    with _candado:
        guardado = _tokens.get(negocio_id)
        if guardado and not renovar and guardado[1] - 300 > time.time():
            return guardado[0]
    clave, secreto = credenciales(negocio)
    try:
        r = requests.post(URL_AUTH, json={"apiKey": clave, "apiSecret": secreto}, timeout=TIEMPO_ESPERA,
                          headers={"Content-Type": "application/json", "Accept": "application/json"})
    except requests.RequestException as e:  # pedir un token nunca crea nada: siempre se puede reintentar
        raise ErrorFudo(f"No se pudo conectar con Fudo ({type(e).__name__})", reintentar=True) from None
    if r.status_code in (401, 403):
        raise ErrorFudo("Fudo rechazó las llaves (FUDO_KEY / FUDO_SECRET): revísalas")
    if r.status_code >= 500 or r.status_code == 429:
        raise ErrorFudo(f"Fudo no respondió bien al pedir el token ({r.status_code})", reintentar=True)
    try:
        datos = r.json()
        token = datos["token"]
        vence = float(datos.get("exp") or time.time() + 23 * 3600)  # la spec lo da como número o como texto
    except (ValueError, KeyError, TypeError):
        raise ErrorFudo("Fudo respondió algo inesperado al pedir el token", reintentar=True) from None
    with _candado:
        _tokens[negocio_id] = (token, vence)
    return token


def _detalle(r):
    """El primer error que manda Fudo, corto (para el panel). Nunca se copia el cuerpo entero a los registros."""
    try:
        error = r.json()["errors"][0]
        return (error.get("detail") or error.get("title") or error.get("code") or "")[:200]
    except (ValueError, KeyError, IndexError, TypeError):
        return ""


def _pedir(negocio_id, negocio, metodo, ruta, escribe=False, **kwargs):
    """Una llamada a la API de Fudo. Si el token venció, se pide otro una vez. Clasifica los errores:
    429 y 5xx -> reintentar; 4xx -> error definitivo; conexión cortada al ESCRIBIR -> dudoso."""
    if not URL_API.startswith("https://"):  # las llaves y los datos de los clientes nunca viajan sin cifrar
        raise ErrorFudo("FUDO_URL_API debe empezar por https://")
    extra = kwargs.pop("headers", {})  # se saca UNA vez: si se repite tras un 401, va con las mismas cabeceras
    for intento in (1, 2):
        token = _token(negocio_id, negocio, renovar=intento == 2)
        cabeceras = {"Authorization": f"Bearer {token}", "Accept": TIPO_JSONAPI, **extra}
        try:
            r = requests.request(metodo, URL_API + ruta, headers=cabeceras, timeout=TIEMPO_ESPERA, **kwargs)
        except requests.ConnectTimeout:
            raise ErrorFudo("Fudo no contestó a tiempo", reintentar=True) from None
        except requests.RequestException as e:
            if escribe:  # pudo llegar a Fudo antes de cortarse: reintentar podría duplicar la venta
                raise ErrorFudo(f"Se cortó la conexión con Fudo ({type(e).__name__}): revisa si la venta quedó "
                                "creada antes de reenviar", dudoso=True) from None
            raise ErrorFudo(f"No se pudo conectar con Fudo ({type(e).__name__})", reintentar=True) from None
        if r.status_code == 401 and intento == 1:
            continue  # token vencido o revocado: se pide uno nuevo y se repite una sola vez
        if r.status_code == 429:
            espera = r.headers.get("Retry-After", "")
            raise ErrorFudo("Fudo pidió esperar (demasiadas peticiones)", reintentar=True,
                            espera=min(int(espera), ESPERA_MAXIMA) if espera.isdigit() else None)
        if r.status_code >= 500:
            raise ErrorFudo(f"Fudo tuvo un error ({r.status_code})", reintentar=True)
        if r.status_code >= 400:
            raise ErrorFudo(f"Fudo rechazó el pedido ({r.status_code}): {_detalle(r)}".strip())
        return r.json() if r.content else {}
    raise ErrorFudo("Fudo rechazó las llaves (FUDO_KEY / FUDO_SECRET): revísalas")


# ---------------------------------------------------------------- armar la venta
def _codigo_fudo(producto):
    codigo = str(producto.get("fudo_id") or "")
    return codigo if codigo.isdigit() and len(codigo) <= 10 else None


def uuid_fijo(*partes):
    """Un uuid con formato v4 (el que pide Fudo) que es SIEMPRE el mismo para el mismo pedido y renglón:
    así, si Fudo lo usa para no duplicar, un reenvío del mismo pedido no crea productos repetidos."""
    huella = hashlib.sha256(":".join(str(p) for p in partes).encode()).digest()[:16]
    return str(uuid.UUID(bytes=huella, version=4))


def _texto_seguro(texto, maximo):
    """Sin saltos de línea ni espacios de más, y cortado al largo que acepta Fudo."""
    return " ".join(str(texto or "").split())[:maximo]


def armar_venta(negocio, pedido):
    """Las operaciones para Fudo: abrir una venta "para llevar" con el nombre del cliente y un comentario con lo
    importante (domicilio o recoger, pago, número de pedido), y agregarle cada producto con su precio y adiciones.
    Lanza ErrorFudo si un producto no tiene su código de Fudo (eso no se arregla reintentando)."""
    por_nombre = {item["nombre"]: item for item in negocio["menu"].values()}
    operaciones = []
    faltan = []
    for i, it in enumerate(json.loads(pedido["items"])):
        producto = negocio["menu"].get(it.get("num"))
        if producto is None or producto["nombre"] != it["nombre"]:
            producto = por_nombre.get(it["nombre"], {})
        codigo = _codigo_fudo(producto)
        if codigo is None:
            faltan.append(it["nombre"])
            continue
        extras = ", ".join(e["nombre"] for e in it.get("extras") or [])
        atributos = {"quantity": it["cantidad"], "price": it.get("precio", producto.get("precio", 0)),
                     # uuid fijo por pedido y renglón: si Fudo lo usa para no duplicar, un reenvío no duplica
                     "uuid": uuid_fijo(pedido["negocio_id"], pedido["id"], i)}
        sabores = ", ".join(it.get("sabores") or [])
        mitad = f"MITAD Y MITAD con {it['mitad']}" if it.get("mitad") else ""
        nota = " | ".join(x for x in (mitad, f"Sabores: {sabores}" if sabores else "", f"+ {extras}" if extras else "") if x)
        if nota:
            atributos["comment"] = _texto_seguro(nota, MAX_COMENTARIO)
        operaciones.append({"op": "add", "data": {
            "type": "Item", "attributes": atributos,
            "relationships": {"product": {"data": {"type": "Product", "id": codigo}},
                              "sale": {"data": {"type": "Sale", "lid": LID_VENTA}}}}})
    if faltan:
        raise ErrorFudo("Estos productos no tienen código de Fudo en el panel (Menú): " + ", ".join(faltan)[:150])
    if not operaciones:
        raise ErrorFudo("El pedido no tiene productos para mandar a Fudo")
    # domicilio = lo que pagó + el descuento - los productos (así cuadra con lo que se cobró de verdad)
    costo_domicilio = pedido["total"] + (pedido["descuento"] or 0) - sum(
        (it.get("precio") or 0) * it["cantidad"] for it in json.loads(pedido["items"]))
    domicilio_fudo = str((negocio.get("fudo") or {}).get("producto_domicilio") or "")
    # Con domicilio gratis por sellos el cliente no lo pagó: no se anota (queda dicho en el comentario)
    if not pedido["recoger"] and not pedido["premio_sellos"] and costo_domicilio > 0 and domicilio_fudo.isdigit():
        operaciones.append({"op": "add", "data": {
            "type": "Item", "attributes": {"quantity": 1, "price": costo_domicilio,
                                           "uuid": uuid_fijo(pedido["negocio_id"], pedido["id"], "domicilio")},
            "relationships": {"product": {"data": {"type": "Product", "id": domicilio_fudo}},
                              "sale": {"data": {"type": "Sale", "lid": LID_VENTA}}}}})
    venta = {"op": "add", "data": {"type": "Sale", "lid": LID_VENTA, "attributes": {
        "saleType": "TAKEAWAY",  # la API pública solo deja escribir EAT-IN o TAKEAWAY (no DELIVERY)
        "customerName": _texto_seguro(pedido["nombre"], MAX_NOMBRE) or "Cliente WhatsApp",
        "comment": _texto_seguro(comentario_venta(negocio, pedido), MAX_COMENTARIO)}}}
    return {"atomic:operations": [venta, *operaciones]}


def comentario_venta(negocio, pedido):
    """Lo que leen los meseros en Fudo: de dónde viene, cómo se entrega, cómo se pagó y las notas."""
    partes = [f"WhatsApp #{pedido['id']}"]
    if pedido["recoger"]:
        partes.append("RECOGE EN EL LOCAL")
    else:
        partes.append(f"DOMICILIO {pedido['zona']}: {pedido['direccion']} tel {pedido['telefono']}")
    pago = config.NOMBRE_PAGO.get(pedido["metodo_pago"], pedido["metodo_pago"]).split(" (")[0]
    estado = "PAGADO" if pedido["estado_pago"] == "APROBADO" else "COBRAR AL ENTREGAR"
    partes.append(f"{estado} {plata(pedido['total'])} ({pago})")
    if pedido["descuento"]:
        gratis = " (domicilio gratis por sellos)" if pedido["premio_sellos"] else ""
        partes.append(f"descuento {plata(pedido['descuento'])}{gratis}")
    if pedido["para"]:
        partes.append(f"PROGRAMADO {textos.hora_local(negocio, pedido['para'])}")
    if pedido["notas"]:
        partes.append(f"Nota: {pedido['notas']}")
    return " | ".join(partes)


def crear_venta(negocio_id, negocio, pedido):
    """Manda el pedido a Fudo. Devuelve el id de la venta en Fudo (o None si Fudo no lo dice)."""
    respuesta = _pedir(negocio_id, negocio, "POST", RUTA_OPERACIONES, escribe=True,
                       data=json.dumps(armar_venta(negocio, pedido)),
                       headers={"Content-Type": TIPO_ATOMICO, "Accept": TIPO_ATOMICO})
    for resultado in respuesta.get("atomic:results") or []:
        datos = (resultado or {}).get("data") or {}
        if datos.get("type") == "Sale" and datos.get("id"):
            return str(datos["id"])[:20]
    return None


# ---------------------------------------------------------------- bandeja de salida
def programar_envio(negocio_id, pedido_id):
    """Llamar cuando un pedido queda pagado. Lo deja en la bandeja y lo manda en segundo plano.
    Si Fudo no está activo para el restaurante, no hace nada."""
    negocio = config.NEGOCIOS.get(negocio_id)
    if not negocio or not activo(negocio):
        return False
    if db.encolar_fudo(negocio_id, pedido_id):
        # La misma fila de la cola para todo el restaurante: los envíos a Fudo van de uno en uno
        cola.encolar(f"fudo:{negocio_id}", procesar_pendientes, negocio_id)
    return True


def procesar_pendientes(negocio_id):
    """Manda a Fudo lo que esté pendiente de este restaurante. Lo llaman la cola (al pagarse un pedido) y las
    tareas automáticas cada minuto (para los reintentos)."""
    negocio = config.NEGOCIOS.get(negocio_id)
    if not negocio or not activo(negocio):
        return
    for pedido in db.reclamar_envios_fudo(negocio_id):
        _enviar_uno(negocio_id, negocio, pedido)


def _enviar_uno(negocio_id, negocio, pedido):
    if pedido["entrega"] == "CANCELADO":  # se canceló mientras esperaba: no se manda
        db.resultado_envio_fudo(pedido["id"], "ERROR", "El pedido se canceló antes de llegar a Fudo")
        return
    try:
        venta = crear_venta(negocio_id, negocio, pedido)
    except ErrorFudo as e:
        intentos = db.intentos_fudo(pedido["id"])
        if e.reintentar and intentos < MAX_INTENTOS:
            espera = e.espera or min(30 * 2 ** (intentos - 1), ESPERA_MAXIMA)  # 30 s, 1 min, 2 min, 4 min...
            db.resultado_envio_fudo(pedido["id"], "PENDIENTE", str(e), espera_segundos=espera)
            log.warning("Fudo: el pedido %s se reintenta en %s s (%s)", pedido["id"], espera, e)
            return
        estado = "DUDOSO" if e.dudoso else "ERROR"
        db.resultado_envio_fudo(pedido["id"], estado, str(e))
        log.warning("Fudo: el pedido %s quedó en %s (%s)", pedido["id"], estado, e)
        notificaciones.fudo_fallo(negocio, pedido["id"], str(e), estado == "DUDOSO")
        return
    except Exception:  # un error nuestro: se registra y queda para que el dueño lo vea (no se pierde)
        log.exception("Fudo: error inesperado con el pedido %s", pedido["id"])
        db.resultado_envio_fudo(pedido["id"], "DUDOSO", "Error inesperado al mandar a Fudo: revisa si quedó creado")
        notificaciones.fudo_fallo(negocio, pedido["id"], "Error inesperado al mandar a Fudo", True)
        return
    db.resultado_envio_fudo(pedido["id"], "ENVIADO", venta_fudo=venta)
    log.info("Fudo: pedido %s creado como venta %s", pedido["id"], venta or "(sin número)")


def revisar_bandeja():
    """Para las tareas automáticas: envíos trabados (el proceso se cayó a mitad de camino) pasan a DUDOSO y se
    avisa; los pendientes cuyo reintento ya toca se mandan."""
    for envio in db.envios_fudo_trabados():
        negocio = config.NEGOCIOS.get(envio["negocio_id"])
        if negocio:
            notificaciones.fudo_fallo(negocio, envio["pedido_id"], "El envío se interrumpió", True)
    for negocio_id in db.negocios_con_envios_fudo():
        cola.encolar(f"fudo:{negocio_id}", procesar_pendientes, negocio_id)


# ---------------------------------------------------------------- para admin.py
def productos(negocio_id, negocio):
    """Todos los productos de Fudo: [(id, nombre, precio)], de 500 en 500 (lo máximo que entrega Fudo)."""
    lista, pagina = [], 1
    while True:
        datos = _pedir(negocio_id, negocio, "GET", "/products",
                       params={"page[size]": 500, "page[number]": pagina})
        filas = datos.get("data") or []
        lista += [(f["id"], f["attributes"].get("name"), f["attributes"].get("price")) for f in filas]
        if len(filas) < 500 or pagina >= 40:  # 40 páginas = 20.000 productos: un tope por si algo falla
            return lista
        pagina += 1
