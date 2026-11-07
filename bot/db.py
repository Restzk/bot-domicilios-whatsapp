"""
BASE DE DATOS (SQLite).
  pedidos   -> cada pedido confirmado, el estado de su pago y de su entrega
  sesiones  -> en qué paso va cada cliente (así no se pierde al reiniciar el servidor)
  mensajes  -> ids de mensajes ya procesados (contra reenvíos de Meta y spam)
  pausas    -> negocios que no están tomando pedidos
  agotados  -> productos que el dueño marcó como agotados

Estados de pago de un pedido:
  CONTRA_ENTREGA  efectivo, se cobra al entregar
  PENDIENTE       esperando la transferencia o el pago del link
  APROBADO        Wompi aprobó el pago (o el dueño confirmó la transferencia)
  RECHAZADO       Wompi rechazó o canceló el pago
  EXPIRADO        el link venció sin pago
  REVISAR         llegó un pago con un monto distinto al del pedido

Estado de entrega (columna "entrega"):
  NULL            en preparación
  EN_CAMINO       el dueño escribió "salio 12"
  CANCELADO       el dueño escribió "cancelar 12"
"""
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from . import config

# Grupos de estados de pago. Se definen una sola vez y de aquí salen las consultas SQL y los filtros del dueño.
ESPERANDO_PAGO = ("PENDIENTE", "REVISAR")
VENDIDO = ("CONTRA_ENTREGA", "APROBADO")


def _sql_en(estados):
    """('A', 'B') para usar en "estado_pago IN ...". Solo recibe las constantes de arriba, nunca texto del cliente."""
    return "(" + ", ".join(f"'{e}'" for e in estados) + ")"


def ahora_utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def hace_utc(**delta):
    """Fecha de hace un rato, en el mismo formato que ahora_utc() (así se puede comparar como texto).
    hace_utc(days=2), hace_utc(minutes=30)..."""
    return (datetime.now(timezone.utc) - timedelta(**delta)).isoformat(timespec="seconds")


@contextmanager
def db():
    """Abre la base, guarda los cambios al salir y los deshace si hubo un error."""
    con = sqlite3.connect(config.DB_PATH, timeout=15)  # espera si otro worker está escribiendo
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()


def iniciar_db():
    with db() as con:
        con.execute("PRAGMA journal_mode=WAL")  # lecturas y escrituras a la vez sin "database is locked"
        con.execute("""
            CREATE TABLE IF NOT EXISTS pedidos (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                negocio_id   TEXT NOT NULL,
                telefono     TEXT NOT NULL,
                nombre       TEXT,
                direccion    TEXT,
                zona         TEXT,
                items        TEXT NOT NULL,      -- JSON: [{"nombre":..., "cantidad":...}]
                total        INTEGER NOT NULL,   -- en pesos
                metodo_pago  TEXT NOT NULL,
                estado_pago  TEXT NOT NULL,
                referencia   TEXT UNIQUE,        -- la que viaja a Wompi (solo link de pago)
                wompi_id     TEXT,               -- id de la transacción en Wompi
                comprobante  TEXT,               -- id de la imagen del comprobante (transferencia)
                creado       TEXT NOT NULL,
                pagado       TEXT
            )""")
        con.execute("""
            CREATE TABLE IF NOT EXISTS sesiones (
                negocio_id   TEXT NOT NULL,
                telefono     TEXT NOT NULL,
                datos        TEXT NOT NULL,      -- JSON con el estado y el carrito
                actualizado  TEXT NOT NULL,
                PRIMARY KEY (negocio_id, telefono)
            )""")
        con.execute("""
            CREATE TABLE IF NOT EXISTS mensajes (
                id           TEXT PRIMARY KEY,   -- id del mensaje en WhatsApp (wamid...)
                telefono     TEXT,
                recibido     TEXT NOT NULL
            )""")
        con.execute("CREATE INDEX IF NOT EXISTS mensajes_por_telefono ON mensajes (telefono, recibido)")
        con.execute("""
            CREATE TABLE IF NOT EXISTS pausas (
                negocio_id   TEXT PRIMARY KEY,   -- si aparece aquí, el bot no toma pedidos nuevos
                desde        TEXT NOT NULL
            )""")
        con.execute("""
            CREATE TABLE IF NOT EXISTS agotados (
                negocio_id   TEXT NOT NULL,
                producto     INTEGER NOT NULL,   -- número del producto en el menú
                PRIMARY KEY (negocio_id, producto)
            )""")
        # El aviso de datos ahora sale en cada conversación: esta tabla (con teléfonos) ya no se necesita
        con.execute("DROP TABLE IF EXISTS avisos_privacidad")
        con.execute("""
            CREATE TABLE IF NOT EXISTS negocios (
                id           TEXT PRIMARY KEY,   -- "don-mario"
                datos        TEXT NOT NULL,      -- JSON: nombre, menú, zonas, horario, pagos... (sin llaves secretas)
                actualizado  TEXT NOT NULL
            )""")
        con.execute("""
            CREATE TABLE IF NOT EXISTS usuarios_panel (
                negocio_id   TEXT PRIMARY KEY,   -- cada restaurante entra al panel web con su clave
                clave_hash   TEXT NOT NULL       -- nunca la clave en texto: solo su hash
            )""")
        con.execute("""
            CREATE TABLE IF NOT EXISTS intentos_panel (
                clave        TEXT NOT NULL,      -- "ip:1.2.3.4" o "negocio:don-mario"
                momento      TEXT NOT NULL       -- cuándo falló la clave
            )""")
        con.execute("CREATE INDEX IF NOT EXISTS intentos_por_clave ON intentos_panel (clave, momento)")
        con.execute("""
            CREATE TABLE IF NOT EXISTS tareas (
                nombre       TEXT PRIMARY KEY,   -- "respaldo"
                ultima       TEXT NOT NULL       -- fecha (YYYY-MM-DD) de la última vez que se hizo
            )""")
        con.execute("""
            CREATE TABLE IF NOT EXISTS pin_dueno (
                negocio_id          TEXT PRIMARY KEY,
                pin_hash            TEXT NOT NULL,   -- nunca el PIN en texto: solo su hash
                desbloqueado_hasta  TEXT             -- hasta cuándo valen los comandos sin volver a pedir el PIN
            )""")
        con.execute("""
            CREATE TABLE IF NOT EXISTS pide_persona (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                negocio_id   TEXT NOT NULL,
                telefono     TEXT NOT NULL,      -- se borra la fila cuando el restaurante lo atiende
                nombre       TEXT,
                pedido_id    INTEGER,
                creado       TEXT NOT NULL,
                UNIQUE (negocio_id, telefono)    -- si insiste, no se le avisa otra vez al restaurante
            )""")
        # Columnas nuevas: se agregan también a bases creadas con una versión anterior del bot
        for columna in ("notas TEXT", "ubicacion TEXT", "entrega TEXT", "despachado TEXT", "sesion TEXT",
                        "por_devolver INTEGER DEFAULT 0",  # 1: entró plata de un pedido que no va a salir
                        "pago_tardio INTEGER DEFAULT 0"):  # 1: pagó con el pedido vencido o rechazado
            _agregar_columna(con, "pedidos", columna)
        # Una conversación crea como máximo un pedido, aunque el cliente mande "si" dos veces a la vez
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS un_pedido_por_sesion ON pedidos (sesion)")
        # Índices para que las consultas frecuentes no recorran toda la tabla a medida que crece
        con.execute("CREATE INDEX IF NOT EXISTS pedidos_por_cliente ON pedidos (negocio_id, telefono)")
        con.execute("CREATE INDEX IF NOT EXISTS pedidos_por_fecha ON pedidos (negocio_id, creado)")
        con.execute("CREATE INDEX IF NOT EXISTS sesiones_por_fecha ON sesiones (actualizado)")


def _agregar_columna(con, tabla, definicion):
    nombre = definicion.split()[0]
    existentes = {fila["name"] for fila in con.execute(f"PRAGMA table_info({tabla})")}
    if nombre not in existentes:
        con.execute(f"ALTER TABLE {tabla} ADD COLUMN {definicion}")


# ---------------------------------------------------------------- mensajes
def mensaje_nuevo(mensaje_id, telefono=None):
    """True la primera vez que llega este mensaje; False si Meta lo está reenviando.
    Meta reintenta cuando tardamos en responder, y sin esto un "2" se sumaría dos veces al carrito."""
    with db() as con:
        cur = con.execute("INSERT OR IGNORE INTO mensajes (id, telefono, recibido) VALUES (?, ?, ?)",
                          (mensaje_id, telefono, ahora_utc()))
        if cur.rowcount and hash(mensaje_id) % 100 == 0:  # de vez en cuando se limpian los de más de 2 días
            limite = hace_utc(days=2)
            con.execute("DELETE FROM mensajes WHERE recibido < ?", (limite,))
            con.execute("DELETE FROM sesiones WHERE actualizado < ?", (limite,))
            con.execute("DELETE FROM pide_persona WHERE creado < ?", (limite,))
        return cur.rowcount == 1


def mensajes_recientes(telefono, segundos=60):
    """Cuántos mensajes mandó este número en los últimos "segundos" (para frenar a quien hace spam)."""
    with db() as con:
        return con.execute("SELECT COUNT(*) FROM mensajes WHERE telefono=? AND recibido >= ?",
                           (telefono, hace_utc(seconds=segundos))).fetchone()[0]


# ---------------------------------------------------------------- privacidad (Ley 1581)
def tiene_pedido_activo(negocio_id, telefono):
    """¿Hay un pedido de este cliente que el negocio todavía necesita (pago por verificar, plata por devolver,
    o sin entregar en las últimas 12 horas)? Mientras exista, no se pueden borrar sus datos."""
    with db() as con:
        return con.execute(
            "SELECT 1 FROM pedidos WHERE negocio_id=? AND telefono=? AND (por_devolver=1 OR"
            " (entrega IS NOT 'CANCELADO' AND ("
            f" estado_pago IN {_sql_en(ESPERANDO_PAGO)} OR"
            f" (estado_pago IN {_sql_en(VENDIDO)} AND creado >= ?)))) LIMIT 1",
            (negocio_id, telefono, hace_utc(hours=12))).fetchone() is not None


def borrar_datos_cliente(negocio_id, telefono):
    """Derecho de supresión: borra la conversación y anonimiza los pedidos del cliente en este negocio.
    Se conservan productos, totales y fechas (sin datos personales) para que el resumen de ventas siga cuadrando.
    Devuelve cuántos pedidos se anonimizaron."""
    anonimo = "borrado-" + hashlib.sha256(f"{negocio_id}:{telefono}".encode()).hexdigest()[:10]
    with db() as con:
        cur = con.execute(
            "UPDATE pedidos SET telefono=?, nombre='(borrado)', direccion='(borrado)', ubicacion=NULL, notas=NULL,"
            " comprobante=NULL WHERE negocio_id=? AND telefono=?", (anonimo, negocio_id, telefono))
        con.execute("DELETE FROM sesiones WHERE negocio_id=? AND telefono=?", (negocio_id, telefono))
        con.execute("DELETE FROM mensajes WHERE telefono=?", (telefono,))
        con.execute("DELETE FROM pide_persona WHERE negocio_id=? AND telefono=?", (negocio_id, telefono))
        return cur.rowcount


# ---------------------------------------------------------------- clientes que piden hablar con una persona
def pedir_persona(negocio_id, telefono, nombre, pedido_id):
    """Anota que el cliente quiere hablar con alguien. Devuelve True si es una petición nueva (hay que avisar)
    y False si ya tenía una sin atender de las últimas 12 horas."""
    with db() as con:
        con.execute("DELETE FROM pide_persona WHERE negocio_id=? AND telefono=? AND creado < ?",
                    (negocio_id, telefono, hace_utc(hours=12)))
        cur = con.execute("INSERT OR IGNORE INTO pide_persona (negocio_id, telefono, nombre, pedido_id, creado)"
                          " VALUES (?, ?, ?, ?, ?)", (negocio_id, telefono, nombre, pedido_id, ahora_utc()))
        return cur.rowcount == 1


def pendientes_persona(negocio_id):
    with db() as con:
        return con.execute("SELECT * FROM pide_persona WHERE negocio_id=? AND creado >= ? ORDER BY id",
                           (negocio_id, hace_utc(hours=12))).fetchall()


def atender_persona(negocio_id, peticion_id):
    """Devuelve True si existía esa petición en este negocio."""
    with db() as con:
        cur = con.execute("DELETE FROM pide_persona WHERE id=? AND negocio_id=?", (peticion_id, negocio_id))
        return cur.rowcount == 1


# ---------------------------------------------------------------- negocios (configuración)
def negocios_guardados():
    """[(id, datos_json)] de todos los negocios, y la fecha del último cambio."""
    with db() as con:
        filas = [(f["id"], f["datos"]) for f in con.execute("SELECT id, datos FROM negocios")]
        version = con.execute("SELECT MAX(actualizado) FROM negocios").fetchone()[0]
    return filas, version


def version_negocios():
    with db() as con:
        return con.execute("SELECT MAX(actualizado) FROM negocios").fetchone()[0]


def guardar_negocio(negocio_id, datos_json, version):
    with db() as con:
        con.execute("INSERT INTO negocios (id, datos, actualizado) VALUES (?, ?, ?) "
                    "ON CONFLICT(id) DO UPDATE SET datos=excluded.datos, actualizado=excluded.actualizado",
                    (negocio_id, datos_json, version))


# ---------------------------------------------------------------- panel web
def guardar_clave_panel(negocio_id, clave_hash):
    with db() as con:
        con.execute("INSERT INTO usuarios_panel (negocio_id, clave_hash) VALUES (?, ?) "
                    "ON CONFLICT(negocio_id) DO UPDATE SET clave_hash=excluded.clave_hash", (negocio_id, clave_hash))


def clave_panel(negocio_id):
    """El hash de la clave del panel de este negocio, o None si no tiene acceso."""
    with db() as con:
        fila = con.execute("SELECT clave_hash FROM usuarios_panel WHERE negocio_id=?", (negocio_id,)).fetchone()
    return fila["clave_hash"] if fila else None


def registrar_intento_fallido(*claves):
    ahora = ahora_utc()
    with db() as con:
        con.executemany("INSERT INTO intentos_panel (clave, momento) VALUES (?, ?)", [(c, ahora) for c in claves])
        con.execute("DELETE FROM intentos_panel WHERE momento < ?", (hace_utc(days=1),))  # no crece sin fin


def intentos_fallidos(clave, segundos):
    with db() as con:
        return con.execute("SELECT COUNT(*) FROM intentos_panel WHERE clave=? AND momento >= ?",
                           (clave, hace_utc(seconds=segundos))).fetchone()[0]


def borrar_intentos(*claves):
    with db() as con:
        con.executemany("DELETE FROM intentos_panel WHERE clave=?", [(c,) for c in claves])


# ---------------------------------------------------------------- PIN de los comandos del dueño
def guardar_pin_dueno(negocio_id, pin_hash):
    """Crea o cambia el PIN. Cambiarlo cierra el acceso abierto con el PIN anterior."""
    with db() as con:
        con.execute("INSERT INTO pin_dueno (negocio_id, pin_hash, desbloqueado_hasta) VALUES (?, ?, NULL) "
                    "ON CONFLICT(negocio_id) DO UPDATE SET pin_hash=excluded.pin_hash, desbloqueado_hasta=NULL",
                    (negocio_id, pin_hash))


def pin_dueno(negocio_id):
    """El hash del PIN de este negocio, o None si no tiene."""
    with db() as con:
        fila = con.execute("SELECT pin_hash FROM pin_dueno WHERE negocio_id=?", (negocio_id,)).fetchone()
    return fila["pin_hash"] if fila else None


def desbloquear_dueno(negocio_id, horas):
    with db() as con:
        con.execute("UPDATE pin_dueno SET desbloqueado_hasta=? WHERE negocio_id=?",
                    (hace_utc(hours=-horas), negocio_id))


def bloquear_dueno(negocio_id):
    with db() as con:
        con.execute("UPDATE pin_dueno SET desbloqueado_hasta=NULL WHERE negocio_id=?", (negocio_id,))


def dueno_desbloqueado(negocio_id):
    with db() as con:
        fila = con.execute("SELECT desbloqueado_hasta FROM pin_dueno WHERE negocio_id=?", (negocio_id,)).fetchone()
    return bool(fila and fila["desbloqueado_hasta"] and fila["desbloqueado_hasta"] > ahora_utc())


# ---------------------------------------------------------------- tareas diarias
def reclamar_tarea(nombre, fecha):
    """True solo para el primero que la pida en esa fecha: si hay varios procesos del servidor,
    la tarea (p. ej. el respaldo) se hace una sola vez al día."""
    with db() as con:
        con.execute("INSERT OR IGNORE INTO tareas (nombre, ultima) VALUES (?, '')", (nombre,))
        cur = con.execute("UPDATE tareas SET ultima=? WHERE nombre=? AND ultima < ?", (fecha, nombre, fecha))
        return cur.rowcount == 1


def soltar_tarea(nombre, fecha, anterior):
    """Si la tarea falló, se devuelve la fecha anterior para que se vuelva a intentar."""
    with db() as con:
        con.execute("UPDATE tareas SET ultima=? WHERE nombre=? AND ultima=?", (anterior, nombre, fecha))


def ultima_vez(nombre):
    """Fecha (YYYY-MM-DD) de la última vez que se hizo la tarea, o None si nunca."""
    with db() as con:
        fila = con.execute("SELECT ultima FROM tareas WHERE nombre=?", (nombre,)).fetchone()
    return fila["ultima"] if fila and fila["ultima"] else None


# ---------------------------------------------------------------- pausa
def esta_pausado(negocio_id):
    with db() as con:
        return con.execute("SELECT 1 FROM pausas WHERE negocio_id=?", (negocio_id,)).fetchone() is not None


def pausar(negocio_id, pausado):
    with db() as con:
        if pausado:
            con.execute("INSERT OR IGNORE INTO pausas (negocio_id, desde) VALUES (?, ?)", (negocio_id, ahora_utc()))
        else:
            con.execute("DELETE FROM pausas WHERE negocio_id=?", (negocio_id,))


# ---------------------------------------------------------------- agotados
def agotados(negocio_id):
    """Números de producto que el dueño marcó como agotados."""
    with db() as con:
        return {f["producto"] for f in con.execute("SELECT producto FROM agotados WHERE negocio_id=?", (negocio_id,))}


def marcar_agotado(negocio_id, producto, agotado):
    with db() as con:
        if agotado:
            con.execute("INSERT OR IGNORE INTO agotados (negocio_id, producto) VALUES (?, ?)", (negocio_id, producto))
        else:
            con.execute("DELETE FROM agotados WHERE negocio_id=? AND producto=?", (negocio_id, producto))


# ---------------------------------------------------------------- sesiones
def cargar_sesion(negocio_id, telefono):
    """Devuelve la conversación del cliente, o None si no existe o ya venció."""
    with db() as con:
        fila = con.execute("SELECT datos, actualizado FROM sesiones WHERE negocio_id=? AND telefono=?",
                           (negocio_id, telefono)).fetchone()
    if fila is None or fila["actualizado"] < hace_utc(minutes=config.SESION_MINUTOS):
        return None
    s = json.loads(fila["datos"])
    # JSON convierte las llaves numéricas en texto ({1: 2} -> {"1": 2}); aquí se devuelven a números
    s["carrito"] = {int(k): v for k, v in s["carrito"].items()}
    return s


def guardar_sesion(negocio_id, telefono, s):
    with db() as con:
        con.execute(
            "INSERT INTO sesiones (negocio_id, telefono, datos, actualizado) VALUES (?,?,?,?) "
            "ON CONFLICT(negocio_id, telefono) DO UPDATE SET datos=excluded.datos, actualizado=excluded.actualizado",
            (negocio_id, telefono, json.dumps(s, ensure_ascii=False), ahora_utc()))


def borrar_sesion(negocio_id, telefono):
    with db() as con:
        con.execute("DELETE FROM sesiones WHERE negocio_id=? AND telefono=?", (negocio_id, telefono))


# ---------------------------------------------------------------- pedidos
def crear_pedido(negocio_id, telefono, nombre, direccion, zona, items, total, metodo_pago, estado_pago, referencia,
                 notas=None, ubicacion=None, sesion=None):
    """Guarda el pedido confirmado. Devuelve (pedido_id, referencia, nuevo).
    "sesion" identifica la conversación: si ya creó un pedido (dos "si" a la vez), se devuelve
    ese mismo pedido con nuevo=False en lugar de crear otro."""
    with db() as con:
        try:
            cur = con.execute(
                "INSERT INTO pedidos (negocio_id, telefono, nombre, direccion, zona, items, total, metodo_pago,"
                " estado_pago, referencia, notas, ubicacion, sesion, creado) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (negocio_id, telefono, nombre, direccion, zona, json.dumps(items, ensure_ascii=False),
                 total, metodo_pago, estado_pago, referencia, notas, ubicacion, sesion, ahora_utc()))
            return cur.lastrowid, referencia, True
        except sqlite3.IntegrityError:
            if sesion is None:
                raise
    with db() as con:
        fila = con.execute("SELECT id, referencia FROM pedidos WHERE sesion=?", (sesion,)).fetchone()
    return fila["id"], fila["referencia"], False


def estado_pedido(pedido_id):
    with db() as con:
        fila = con.execute("SELECT estado_pago FROM pedidos WHERE id=?", (pedido_id,)).fetchone()
    return fila["estado_pago"] if fila else None


def ultimo_pedido(negocio_id, telefono, metodo=None, estado=None):
    """El pedido más reciente de este cliente (o None), opcionalmente de un método y estado de pago.
    Nunca devuelve pedidos cancelados por el negocio."""
    sql = "SELECT * FROM pedidos WHERE negocio_id=? AND telefono=? AND entrega IS NOT 'CANCELADO'"
    params = [negocio_id, telefono]
    if metodo:
        sql += " AND metodo_pago=?"
        params.append(metodo)
    if estado:
        sql += " AND estado_pago=?"
        params.append(estado)
    with db() as con:
        return con.execute(sql + " ORDER BY id DESC LIMIT 1", params).fetchone()


def transferencia_pendiente(negocio_id, telefono):
    """El pedido por transferencia más reciente de este cliente que aún no se paga (o None)."""
    return ultimo_pedido(negocio_id, telefono, metodo="transferencia", estado="PENDIENTE")


def pedido_por_referencia(negocio_id, referencia):
    """El pedido de un link de Wompi (lo usa la página de pago de la demostración)."""
    with db() as con:
        return con.execute("SELECT * FROM pedidos WHERE referencia=? AND negocio_id=?",
                           (referencia, negocio_id)).fetchone()


def reiniciar_negocio(negocio_id, telefonos=()):
    """Borra pedidos, conversaciones, agotados y pausa de UN negocio (solo para el de demostración)."""
    with db() as con:
        for tabla in ("pedidos", "sesiones", "agotados", "pausas", "pide_persona"):
            con.execute(f"DELETE FROM {tabla} WHERE negocio_id=?", (negocio_id,))
        con.executemany("DELETE FROM mensajes WHERE telefono=?", [(t,) for t in telefonos])
        # Si ya no queda ningún pedido de nadie, la numeración vuelve a empezar en #1 (solo pasa en la base de la demo)
        if con.execute("SELECT COUNT(*) FROM pedidos").fetchone()[0] == 0:
            con.execute("DELETE FROM sqlite_sequence WHERE name='pedidos'")


def registrar_pago_wompi(negocio_id, referencia, estado_wompi, monto, moneda, wompi_id):
    """Cambia el estado del pedido según un aviso de Wompi (ya verificado). Devuelve None si nada cambió,
    o {"pedido": fila_antes_del_cambio, "estado": ..., "tardio": bool}.
    Cada UPDATE solo aplica desde ciertos estados, así un aviso repetido no hace nada."""
    with db() as con:
        pedido = con.execute("SELECT * FROM pedidos WHERE referencia=? AND negocio_id=?",
                             (referencia, negocio_id)).fetchone()
        if pedido is None:
            return None  # referencia que no es nuestra
        cancelado = pedido["entrega"] == "CANCELADO"  # si entra plata de un pedido cancelado, hay que devolverla

        if estado_wompi == "APPROVED":
            if monto != pedido["total"] * 100 or moneda != "COP":
                # El valor pagado no coincide con el pedido: no se despacha, lo revisa una persona.
                # Nunca se baja de APROBADO a REVISAR, ni se vuelve a alertar si ya estaba en REVISAR.
                cur = con.execute("UPDATE pedidos SET estado_pago='REVISAR', wompi_id=?, por_devolver=? "
                                  "WHERE id=? AND estado_pago NOT IN ('APROBADO', 'REVISAR')",
                                  (wompi_id, int(cancelado), pedido["id"]))
                return {"pedido": pedido, "estado": "REVISAR", "tardio": False} if cur.rowcount else None
            # El dinero llegó, aunque tarde o tras un rechazo previo (el cliente pudo reintentar
            # con el mismo link): nunca se ignora, pero se confirma con el cliente antes de despachar
            tardio = pedido["estado_pago"] != "PENDIENTE" or cancelado
            cur = con.execute("UPDATE pedidos SET estado_pago='APROBADO', wompi_id=?, pagado=?, pago_tardio=?,"
                              " por_devolver=? WHERE id=? AND estado_pago!='APROBADO'",
                              (wompi_id, ahora_utc(), int(tardio), int(cancelado), pedido["id"]))
            if cur.rowcount == 0:
                return None
            return {"pedido": pedido, "estado": "APROBADO", "tardio": tardio}

        if estado_wompi in ("DECLINED", "ERROR", "VOIDED"):
            cur = con.execute("UPDATE pedidos SET estado_pago='RECHAZADO', wompi_id=? "
                              "WHERE id=? AND estado_pago='PENDIENTE'", (wompi_id, pedido["id"]))
            if cur.rowcount:
                return {"pedido": pedido, "estado": "RECHAZADO", "tardio": False}
    return None


def expirar_links(negocio_id, minutos):
    """Marca EXPIRADO los links de este negocio que llevan más de "minutos" sin pagarse."""
    with db() as con:
        con.execute("UPDATE pedidos SET estado_pago='EXPIRADO' WHERE negocio_id=? AND metodo_pago='link'"
                    " AND estado_pago='PENDIENTE' AND creado < ?", (negocio_id, hace_utc(minutes=minutos)))


def guardar_comprobante(pedido_id, media_id):
    with db() as con:
        con.execute("UPDATE pedidos SET comprobante=? WHERE id=?", (media_id, pedido_id))


def guardar_ubicacion(pedido_id, ubicacion):
    with db() as con:
        con.execute("UPDATE pedidos SET ubicacion=? WHERE id=?", (ubicacion, pedido_id))


def obtener_pedido(negocio_id, pedido_id):
    """Siempre filtrando por negocio: un dueño nunca puede ver ni tocar pedidos de otro negocio."""
    with db() as con:
        return con.execute("SELECT * FROM pedidos WHERE id=? AND negocio_id=?", (pedido_id, negocio_id)).fetchone()


def marcar_pago_manual(negocio_id, pedido_id, estado):
    """El dueño confirma o rechaza a mano un pago (transferencia vista en su banco, o un pedido en REVISAR).
    Solo cambia pedidos que están esperando decisión y no fueron cancelados. Devuelve True si cambió algo."""
    pagado = ahora_utc() if estado == "APROBADO" else None
    with db() as con:
        cur = con.execute(
            "UPDATE pedidos SET estado_pago=?, pagado=? WHERE id=? AND negocio_id=?"
            f" AND estado_pago IN {_sql_en(ESPERANDO_PAGO)} AND entrega IS NOT 'CANCELADO'",
            (estado, pagado, pedido_id, negocio_id))
        return cur.rowcount == 1


def pedidos_por_atender(negocio_id, limite=15):
    """Lo que el dueño tiene que mirar: pagos por verificar y pedidos de las últimas 12 horas."""
    with db() as con:
        return con.execute(
            f"SELECT * FROM pedidos WHERE negocio_id=? AND (estado_pago IN {_sql_en(ESPERANDO_PAGO)} OR creado >= ?)"
            " AND estado_pago NOT IN ('EXPIRADO', 'RECHAZADO') AND entrega IS NOT 'CANCELADO'"
            " ORDER BY id DESC LIMIT ?", (negocio_id, hace_utc(hours=12), limite)).fetchall()


def marcar_entrega(negocio_id, pedido_id, entrega):
    """EN_CAMINO solo para pedidos pagados (o en efectivo) que aún no salen; CANCELADO para cualquiera
    que no esté ya cancelado. Devuelve True si cambió algo."""
    with db() as con:
        if entrega == "EN_CAMINO":
            cur = con.execute(
                "UPDATE pedidos SET entrega='EN_CAMINO', despachado=? WHERE id=? AND negocio_id=? AND entrega IS NULL"
                f" AND estado_pago IN {_sql_en(VENDIDO)}", (ahora_utc(), pedido_id, negocio_id))
        else:
            cur = con.execute("UPDATE pedidos SET entrega='CANCELADO' WHERE id=? AND negocio_id=?"
                              " AND entrega IS NOT 'CANCELADO'", (pedido_id, negocio_id))
        return cur.rowcount == 1


def marcar_por_devolver(negocio_id, pedido_id, por_devolver=True):
    """Anota si hay plata por devolverle al cliente de este pedido. Devuelve True si cambió algo."""
    with db() as con:
        cur = con.execute("UPDATE pedidos SET por_devolver=? WHERE id=? AND negocio_id=? AND por_devolver=?",
                          (int(por_devolver), pedido_id, negocio_id, int(not por_devolver)))
        return cur.rowcount == 1


def pedidos_por_devolver(negocio_id):
    """Pedidos con plata por devolver. No caducan: se quedan hasta que el dueño diga que la devolvió."""
    with db() as con:
        return con.execute("SELECT * FROM pedidos WHERE negocio_id=? AND por_devolver=1 ORDER BY id",
                           (negocio_id,)).fetchall()


def pedidos_desde(negocio_id, desde_utc):
    """Pedidos creados desde una fecha (texto ISO en UTC), para el resumen de ventas."""
    with db() as con:
        return con.execute("SELECT * FROM pedidos WHERE negocio_id=? AND creado >= ? ORDER BY id",
                           (negocio_id, desde_utc)).fetchall()
