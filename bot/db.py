"""
BASE DE DATOS (SQLite).
  pedidos   -> cada pedido confirmado, el estado de su pago y de su entrega
  sesiones  -> en qué paso va cada cliente (así no se pierde al reiniciar el servidor)
  mensajes  -> ids de mensajes ya procesados (contra reenvíos de Meta y spam)
  pausas    -> negocios que no están tomando pedidos
  agotados  -> productos que el dueño marcó como agotados
  ingredientes_agotados -> ingredientes que se acabaron ("carne desmechada") y con qué se reemplazan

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
  ENTREGADO       el dueño escribió "entregado 12" (suma un sello y se le pide la calificación al cliente)
  CANCELADO       el dueño escribió "cancelar 12"

Fidelidad:
  cupones / cupones_usados -> códigos de descuento; un uso por cliente lo impone la base (UNIQUE)
  sellos                   -> pedidos entregados de cada cliente; al llegar a la meta, domicilio gratis
  calificaciones           -> 1 a 5 estrellas por pedido entregado
Los clientes se guardan ahí con su "huella" (cliente_huella), no con el teléfono.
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
        con.execute("""
            CREATE TABLE IF NOT EXISTS ingredientes_agotados (
                negocio_id   TEXT NOT NULL,
                ingrediente  TEXT NOT NULL,      -- como lo escribió el dueño: "carne desmechada"
                reemplazo    TEXT,               -- "pollo desmechado", o NULL si el producto sale sin él
                PRIMARY KEY (negocio_id, ingrediente)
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
            CREATE TABLE IF NOT EXISTS cartas (
                token        TEXT PRIMARY KEY,   -- sha256 del link de la carta (el link en sí no se guarda)
                negocio_id   TEXT NOT NULL,
                telefono     TEXT NOT NULL,
                creado       TEXT NOT NULL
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
        con.execute("""
            CREATE TABLE IF NOT EXISTS cupones (
                negocio_id   TEXT NOT NULL,
                codigo       TEXT NOT NULL,      -- siempre en MAYÚSCULAS
                tipo         TEXT NOT NULL,      -- "porcentaje" o "valor"
                valor        INTEGER NOT NULL,   -- 10 (= 10 %) o 5000 (= $5.000)
                usos_max     INTEGER NOT NULL,   -- cuántas personas lo pueden usar en total
                usos         INTEGER NOT NULL DEFAULT 0,
                vence        TEXT,               -- fecha UTC; NULL = no vence
                activo       INTEGER NOT NULL DEFAULT 1,
                creado       TEXT NOT NULL,
                PRIMARY KEY (negocio_id, codigo)
            )""")
        con.execute("""
            CREATE TABLE IF NOT EXISTS cupones_usados (
                negocio_id   TEXT NOT NULL,
                codigo       TEXT NOT NULL,
                cliente      TEXT NOT NULL,      -- huella del teléfono (no el teléfono): sigue valiendo si borra sus datos
                pedido_id    INTEGER NOT NULL,
                UNIQUE (negocio_id, codigo, cliente)  -- un cupón, una vez por cliente: lo impone la base
            )""")
        con.execute("""
            CREATE TABLE IF NOT EXISTS sellos (
                negocio_id   TEXT NOT NULL,
                cliente      TEXT NOT NULL,      -- huella del teléfono
                cuenta       INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (negocio_id, cliente)
            )""")
        con.execute("""
            CREATE TABLE IF NOT EXISTS calificaciones (
                pedido_id    INTEGER PRIMARY KEY, -- una calificación por pedido
                negocio_id   TEXT NOT NULL,
                telefono     TEXT NOT NULL,
                estrellas    INTEGER,             -- NULL: se pidió y todavía no responde
                comentario   TEXT,
                pedida       TEXT NOT NULL,
                respondida   TEXT
            )""")
        con.execute("CREATE INDEX IF NOT EXISTS calificaciones_por_cliente ON calificaciones (negocio_id, telefono)")
        # "Bandeja de salida" hacia Fudo: cada pedido pagado deja aquí su envío pendiente ANTES de llamar a Fudo.
        # Si Fudo falla o el servidor se reinicia, el envío sigue aquí y se reintenta: ningún pedido se pierde.
        con.execute("""
            CREATE TABLE IF NOT EXISTS fudo_envios (
                pedido_id    INTEGER PRIMARY KEY, -- un envío por pedido: imposible mandarlo dos veces por error
                negocio_id   TEXT NOT NULL,
                estado       TEXT NOT NULL,       -- PENDIENTE, ENVIANDO, ENVIADO, ERROR, DUDOSO, MANUAL
                intentos     INTEGER NOT NULL DEFAULT 0,
                proximo      TEXT NOT NULL,       -- cuándo se puede volver a intentar (UTC)
                venta_fudo   TEXT,                -- id de la venta en Fudo
                error        TEXT,                -- el último error, para mostrárselo al dueño (sin datos personales)
                actualizado  TEXT NOT NULL
            )""")
        con.execute("CREATE INDEX IF NOT EXISTS fudo_por_estado ON fudo_envios (estado, proximo)")
        con.execute("""
            CREATE TABLE IF NOT EXISTS cierres (
                negocio_id   TEXT NOT NULL,
                clave        TEXT NOT NULL,      -- "zona:3" (un barrio cerrado) o "limite_km" (no más lejos de X km)
                valor        REAL,               -- para "limite_km": los km máximos
                hasta        TEXT,               -- UTC; NULL = hasta que el dueño lo vuelva a abrir
                PRIMARY KEY (negocio_id, clave)
            )""")
        # Columnas nuevas: se agregan también a bases creadas con una versión anterior del bot
        for columna in ("notas TEXT", "ubicacion TEXT", "entrega TEXT", "despachado TEXT", "sesion TEXT",
                        "por_devolver INTEGER DEFAULT 0",  # 1: entró plata de un pedido que no va a salir
                        "pago_tardio INTEGER DEFAULT 0",   # 1: pagó con el pedido vencido o rechazado
                        "entregado TEXT",                  # cuándo se marcó entregado
                        "descuento INTEGER DEFAULT 0",     # pesos descontados (cupón + domicilio gratis)
                        "cupon TEXT",                      # código del cupón usado
                        "premio_sellos INTEGER DEFAULT 0", # sellos que se gastaron en este pedido (domicilio gratis)
                        "beneficio_devuelto INTEGER DEFAULT 0",  # 1: el cupón/sellos se devolvieron (pedido caído)
                        "para TEXT",                       # pedido programado: fecha y hora local (ISO)
                        "recordado INTEGER DEFAULT 0",     # 1: ya se le recordó al dueño el pedido programado
                        "recoger INTEGER DEFAULT 0",       # 1: el cliente lo recoge en el local (sin domicilio)
                        "km REAL"):                        # distancia al local, si mandó su ubicación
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
            con.execute("DELETE FROM cartas WHERE creado < ?", (limite,))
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


def cliente_huella(negocio_id, telefono):
    """Una "huella" del cliente: sirve para contar sus sellos y sus cupones usados sin guardar su teléfono.
    No se puede volver atrás para sacar el teléfono, y sigue igual aunque borre sus datos: así borrar
    los datos no sirve como truco para volver a usar un cupón."""
    return hashlib.sha256(f"cliente:{negocio_id}:{telefono}".encode()).hexdigest()[:24]


def borrar_datos_cliente(negocio_id, telefono):
    """Derecho de supresión: borra la conversación y anonimiza los pedidos del cliente en este negocio.
    Se conservan productos, totales y fechas (sin datos personales) para que el resumen de ventas siga cuadrando.
    Devuelve cuántos pedidos se anonimizaron."""
    anonimo = "borrado-" + hashlib.sha256(f"{negocio_id}:{telefono}".encode()).hexdigest()[:10]
    with db() as con:
        cur = con.execute(
            "UPDATE pedidos SET telefono=?, nombre='(borrado)', direccion='(borrado)', ubicacion=NULL, km=NULL, notas=NULL,"
            " comprobante=NULL WHERE negocio_id=? AND telefono=?", (anonimo, negocio_id, telefono))
        con.execute("DELETE FROM sesiones WHERE negocio_id=? AND telefono=?", (negocio_id, telefono))
        con.execute("DELETE FROM mensajes WHERE telefono=?", (telefono,))
        con.execute("DELETE FROM pide_persona WHERE negocio_id=? AND telefono=?", (negocio_id, telefono))
        con.execute("DELETE FROM cartas WHERE negocio_id=? AND telefono=?", (negocio_id, telefono))
        con.execute("UPDATE calificaciones SET telefono=?, comentario=NULL WHERE negocio_id=? AND telefono=?",
                    (anonimo, negocio_id, telefono))
        con.execute("DELETE FROM sellos WHERE negocio_id=? AND cliente=?", (negocio_id, cliente_huella(negocio_id, telefono)))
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


MAX_INGREDIENTES_AGOTADOS = 30  # por negocio: de sobra para un día malo, y nadie llena la base escribiendo


def ingredientes_agotados(negocio_id):
    """{ingrediente: reemplazo o None} de lo que el dueño marcó con "agotado carne desmechada por pollo"."""
    with db() as con:
        return {f["ingrediente"]: f["reemplazo"] for f in con.execute(
            "SELECT ingrediente, reemplazo FROM ingredientes_agotados WHERE negocio_id=? ORDER BY ingrediente",
            (negocio_id,))}


def marcar_ingrediente_agotado(negocio_id, ingrediente, reemplazo):
    """Guarda (o cambia el reemplazo de) un ingrediente agotado. False si ya hay demasiados."""
    with db() as con:
        ya_esta = con.execute("SELECT 1 FROM ingredientes_agotados WHERE negocio_id=? AND ingrediente=?",
                              (negocio_id, ingrediente)).fetchone()
        cuantos = con.execute("SELECT COUNT(*) FROM ingredientes_agotados WHERE negocio_id=?", (negocio_id,)).fetchone()[0]
        if not ya_esta and cuantos >= MAX_INGREDIENTES_AGOTADOS:
            return False
        con.execute("INSERT INTO ingredientes_agotados (negocio_id, ingrediente, reemplazo) VALUES (?, ?, ?) "
                    "ON CONFLICT (negocio_id, ingrediente) DO UPDATE SET reemplazo=excluded.reemplazo",
                    (negocio_id, ingrediente, reemplazo))
        return True


def quitar_ingrediente_agotado(negocio_id, ingrediente):
    """El ingrediente volvió. True si estaba marcado."""
    with db() as con:
        return con.execute("DELETE FROM ingredientes_agotados WHERE negocio_id=? AND ingrediente=?",
                           (negocio_id, ingrediente)).rowcount > 0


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


# ---------------------------------------------------------------- links a la carta virtual
def crear_carta(token, negocio_id, telefono):
    """Anota un link nuevo a la carta. token es el sha256 del link: quien lea la base no puede abrir cartas."""
    with db() as con:
        con.execute("INSERT OR REPLACE INTO cartas (token, negocio_id, telefono, creado) VALUES (?,?,?,?)",
                    (token, negocio_id, telefono, ahora_utc()))


def carta_por_token(token, minutos):
    """(negocio_id, telefono) del link, o None si no existe o tiene más de "minutos"."""
    with db() as con:
        fila = con.execute("SELECT negocio_id, telefono FROM cartas WHERE token=? AND creado >= ?",
                           (token, hace_utc(minutes=minutos))).fetchone()
    return (fila["negocio_id"], fila["telefono"]) if fila else None


# ---------------------------------------------------------------- pedidos
class BeneficioNoDisponible(Exception):
    """El cupón o los sellos ya no se pueden usar (otro los gastó, se agotaron o vencieron). El pedido no se crea."""
    def __init__(self, que):
        super().__init__(que)
        self.que = que  # "cupon" o "sellos"


def crear_pedido(negocio_id, telefono, nombre, direccion, zona, items, total, metodo_pago, estado_pago, referencia,
                 notas=None, ubicacion=None, sesion=None, descuento=0, cupon=None, premio_sellos=0, para=None,
                 recoger=False, km=None):
    """Guarda el pedido confirmado. Devuelve (pedido_id, referencia, nuevo).
    "sesion" identifica la conversación: si ya creó un pedido (dos "si" a la vez), se devuelve
    ese mismo pedido con nuevo=False en lugar de crear otro.
    El cupón y los sellos se GASTAN aquí, en la misma transacción que crea el pedido: o pasa todo o no pasa nada.
    Si alguno ya no está disponible, lanza BeneficioNoDisponible y el pedido no se guarda."""
    with db() as con:
        try:
            cur = con.execute(
                "INSERT INTO pedidos (negocio_id, telefono, nombre, direccion, zona, items, total, metodo_pago,"
                " estado_pago, referencia, notas, ubicacion, sesion, creado, descuento, cupon, premio_sellos, para,"
                " recoger, km) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (negocio_id, telefono, nombre, direccion, zona, json.dumps(items, ensure_ascii=False),
                 total, metodo_pago, estado_pago, referencia, notas, ubicacion, sesion, ahora_utc(),
                 descuento, cupon, premio_sellos, para, int(bool(recoger)), km))
        except sqlite3.IntegrityError:
            if sesion is None:
                raise
            cur = None
        if cur is not None:
            pedido_id = cur.lastrowid
            huella = cliente_huella(negocio_id, telefono)
            if cupon:
                # Un solo UPDATE que revisa todo a la vez: dos pedidos simultáneos no pueden pasar el límite de usos
                usado = con.execute(
                    "UPDATE cupones SET usos=usos+1 WHERE negocio_id=? AND codigo=? AND activo=1 AND usos<usos_max"
                    " AND (vence IS NULL OR vence>=?)", (negocio_id, cupon, ahora_utc())).rowcount
                if not usado:
                    raise BeneficioNoDisponible("cupon")
                try:
                    con.execute("INSERT INTO cupones_usados (negocio_id, codigo, cliente, pedido_id) VALUES (?,?,?,?)",
                                (negocio_id, cupon, huella, pedido_id))
                except sqlite3.IntegrityError:
                    raise BeneficioNoDisponible("cupon") from None
            if premio_sellos:
                gastados = con.execute("UPDATE sellos SET cuenta=cuenta-? WHERE negocio_id=? AND cliente=? AND cuenta>=?",
                                       (premio_sellos, negocio_id, huella, premio_sellos)).rowcount
                if not gastados:
                    raise BeneficioNoDisponible("sellos")
            return pedido_id, referencia, True
    with db() as con:
        fila = con.execute("SELECT id, referencia FROM pedidos WHERE sesion=?", (sesion,)).fetchone()
    return fila["id"], fila["referencia"], False


def devolver_beneficios():
    """Si un pedido que usó un cupón o sellos se cae (cancelado, link vencido o pago rechazado), el cliente los
    recupera. Cada pedido se devuelve una sola vez: primero se "reclama" con beneficio_devuelto=0 -> 1."""
    with db() as con:
        caidos = con.execute(
            "SELECT * FROM pedidos WHERE beneficio_devuelto=0 AND (cupon IS NOT NULL OR premio_sellos>0) AND"
            " (entrega='CANCELADO' OR estado_pago IN ('EXPIRADO', 'RECHAZADO'))").fetchall()
        for p in caidos:
            if not con.execute("UPDATE pedidos SET beneficio_devuelto=1 WHERE id=? AND beneficio_devuelto=0",
                               (p["id"],)).rowcount:
                continue
            # Solo se devuelve lo que de verdad se cobró: el uso del cupón únicamente si está anotado en ESTE pedido
            if p["cupon"] and con.execute("DELETE FROM cupones_usados WHERE pedido_id=?", (p["id"],)).rowcount:
                con.execute("UPDATE cupones SET usos=usos-1 WHERE negocio_id=? AND codigo=? AND usos>0",
                            (p["negocio_id"], p["cupon"]))
            # (premio_sellos queda en 0 si no se pudieron volver a cobrar: ver _volver_a_cobrar_beneficios)
            if p["premio_sellos"] and not p["telefono"].startswith("borrado-"):
                _sumar_sellos(con, p["negocio_id"], cliente_huella(p["negocio_id"], p["telefono"]), p["premio_sellos"])


def _volver_a_cobrar_beneficios(con, pedido):
    """Un pago aprobado llegó a un pedido al que YA se le habían devuelto el cupón o los sellos (su primer pago fue
    rechazado y el cliente reintentó con el mismo link). Como el pedido sí sale con descuento, se vuelven a gastar
    en la misma transacción: así el cupón no queda libre para usarlo otra vez.
    Devuelve False si no se pudo (el cliente ya los había vuelto a usar en otro pedido): el dueño recibe un aviso.
    Si el pedido no tenía beneficios devueltos, no hace nada y devuelve True."""
    if not pedido["beneficio_devuelto"]:
        return True
    con.execute("UPDATE pedidos SET beneficio_devuelto=0 WHERE id=?", (pedido["id"],))
    huella = cliente_huella(pedido["negocio_id"], pedido["telefono"])
    ok = True
    if pedido["cupon"]:
        try:  # la plata ya entró: el uso se cuenta aunque el cupón ya esté en su límite
            con.execute("INSERT INTO cupones_usados (negocio_id, codigo, cliente, pedido_id) VALUES (?,?,?,?)",
                        (pedido["negocio_id"], pedido["cupon"], huella, pedido["id"]))
            con.execute("UPDATE cupones SET usos=usos+1 WHERE negocio_id=? AND codigo=?",
                        (pedido["negocio_id"], pedido["cupon"]))
        except sqlite3.IntegrityError:
            ok = False  # ya lo había usado en otro pedido: este descuento no le correspondía
    if pedido["premio_sellos"] and not pedido["telefono"].startswith("borrado-"):
        gastados = con.execute("UPDATE sellos SET cuenta=cuenta-? WHERE negocio_id=? AND cliente=? AND cuenta>=?",
                               (pedido["premio_sellos"], pedido["negocio_id"], huella, pedido["premio_sellos"])).rowcount
        if not gastados:
            # No se pudieron cobrar: se anota que este pedido NO gastó sellos, para que si luego se cancela no se
            # le devuelvan sellos que nunca pagó (el descuento ya hecho queda a la vista en la columna "descuento")
            con.execute("UPDATE pedidos SET premio_sellos=0 WHERE id=?", (pedido["id"],))
            ok = False
    return ok


# ---------------------------------------------------------------- cupones
def crear_cupon(negocio_id, codigo, tipo, valor, usos_max, vence):
    """Devuelve False si ya existe un cupón con ese código en este negocio."""
    with db() as con:
        try:
            con.execute("INSERT INTO cupones (negocio_id, codigo, tipo, valor, usos_max, vence, creado)"
                        " VALUES (?,?,?,?,?,?,?)", (negocio_id, codigo, tipo, valor, usos_max, vence, ahora_utc()))
            return True
        except sqlite3.IntegrityError:
            return False


def cupones(negocio_id):
    with db() as con:
        return con.execute("SELECT * FROM cupones WHERE negocio_id=? ORDER BY activo DESC, creado DESC",
                           (negocio_id,)).fetchall()


def hay_cupones_activos(negocio_id):
    with db() as con:
        return con.execute("SELECT 1 FROM cupones WHERE negocio_id=? AND activo=1 AND usos<usos_max"
                           " AND (vence IS NULL OR vence>=?) LIMIT 1", (negocio_id, ahora_utc())).fetchone() is not None


def desactivar_cupon(negocio_id, codigo):
    with db() as con:
        return con.execute("UPDATE cupones SET activo=0 WHERE negocio_id=? AND codigo=? AND activo=1",
                           (negocio_id, codigo)).rowcount == 1


def revisar_cupon(negocio_id, codigo, telefono):
    """(cupón, None) si este cliente lo puede usar ahora, o (None, motivo). Solo revisa: se gasta en crear_pedido."""
    with db() as con:
        c = con.execute("SELECT * FROM cupones WHERE negocio_id=? AND codigo=?", (negocio_id, codigo)).fetchone()
        if c is None or not c["activo"]:
            return None, "no_existe"
        if c["vence"] and c["vence"] < ahora_utc():
            return None, "vencido"
        if c["usos"] >= c["usos_max"]:
            return None, "agotado"
        ya = con.execute("SELECT 1 FROM cupones_usados WHERE negocio_id=? AND codigo=? AND cliente=?",
                         (negocio_id, codigo, cliente_huella(negocio_id, telefono))).fetchone()
    return (None, "usado") if ya else (c, None)


# ---------------------------------------------------------------- sellos
def _sumar_sellos(con, negocio_id, cliente, cantidad):
    con.execute("INSERT INTO sellos (negocio_id, cliente, cuenta) VALUES (?, ?, ?) "
                "ON CONFLICT(negocio_id, cliente) DO UPDATE SET cuenta=cuenta+excluded.cuenta",
                (negocio_id, cliente, cantidad))


def sellos(negocio_id, telefono):
    with db() as con:
        fila = con.execute("SELECT cuenta FROM sellos WHERE negocio_id=? AND cliente=?",
                           (negocio_id, cliente_huella(negocio_id, telefono))).fetchone()
    return fila["cuenta"] if fila else 0


# ---------------------------------------------------------------- calificaciones
def pedir_calificacion(negocio_id, pedido_id, telefono):
    with db() as con:
        con.execute("INSERT OR IGNORE INTO calificaciones (pedido_id, negocio_id, telefono, pedida) VALUES (?,?,?,?)",
                    (pedido_id, negocio_id, telefono, ahora_utc()))


def calificacion_pendiente(negocio_id, telefono):
    """El pedido entregado más reciente de este cliente que espera calificación (de las últimas 24 h), o None."""
    with db() as con:
        return con.execute("SELECT * FROM calificaciones WHERE negocio_id=? AND telefono=? AND estrellas IS NULL"
                           " AND pedida >= ? ORDER BY pedido_id DESC LIMIT 1",
                           (negocio_id, telefono, hace_utc(hours=24))).fetchone()


def calificar(negocio_id, pedido_id, telefono, estrellas):
    """Guarda las estrellas. Solo una vez por pedido y solo el cliente de ese pedido. True si se guardó."""
    with db() as con:
        return con.execute("UPDATE calificaciones SET estrellas=?, respondida=? WHERE pedido_id=? AND negocio_id=?"
                           " AND telefono=? AND estrellas IS NULL",
                           (estrellas, ahora_utc(), pedido_id, negocio_id, telefono)).rowcount == 1


def comentar_calificacion(negocio_id, pedido_id, telefono, comentario):
    with db() as con:
        return con.execute("UPDATE calificaciones SET comentario=? WHERE pedido_id=? AND negocio_id=? AND telefono=?"
                           " AND estrellas IS NOT NULL AND comentario IS NULL",
                           (comentario, pedido_id, negocio_id, telefono)).rowcount == 1


def calificaciones_desde(negocio_id, desde_utc):
    with db() as con:
        return con.execute("SELECT * FROM calificaciones WHERE negocio_id=? AND estrellas IS NOT NULL"
                           " AND respondida >= ? ORDER BY pedido_id DESC", (negocio_id, desde_utc)).fetchall()


# ---------------------------------------------------------------- clientes que vuelven
def ultimo_pedido_vendido(negocio_id, telefono):
    """El último pedido que de verdad se vendió a este cliente (para "repetir")."""
    with db() as con:
        return con.execute(
            "SELECT * FROM pedidos WHERE negocio_id=? AND telefono=? AND entrega IS NOT 'CANCELADO'"
            f" AND estado_pago IN {_sql_en(VENDIDO)} ORDER BY id DESC LIMIT 1", (negocio_id, telefono)).fetchone()


def clientes_que_repiten(negocio_id, telefonos):
    """Cuántos de estos teléfonos tienen 2 o más pedidos vendidos en este negocio (en toda la historia)."""
    telefonos = list(telefonos)
    if not telefonos:
        return 0
    marcas = ",".join("?" * len(telefonos))
    with db() as con:
        return con.execute(
            f"SELECT COUNT(*) FROM (SELECT telefono FROM pedidos WHERE negocio_id=? AND telefono IN ({marcas})"
            f" AND entrega IS NOT 'CANCELADO' AND estado_pago IN {_sql_en(VENDIDO)}"
            " GROUP BY telefono HAVING COUNT(*) >= 2)", [negocio_id, *telefonos]).fetchone()[0]


# ---------------------------------------------------------------- pedidos programados
def programados_por_recordar(minutos):
    """Pedidos programados que empiezan dentro de "minutos" y todavía no se le recordaron al dueño.
    "para" se guarda en UTC con el mismo formato que ahora_utc(), así se compara como texto."""
    with db() as con:
        return con.execute(
            "SELECT * FROM pedidos WHERE para IS NOT NULL AND recordado=0 AND para <= ? AND entrega IS NULL"
            f" AND estado_pago IN {_sql_en(VENDIDO)}", (hace_utc(minutes=-minutos),)).fetchall()


def marcar_recordado(pedido_id):
    with db() as con:
        return con.execute("UPDATE pedidos SET recordado=1 WHERE id=? AND recordado=0", (pedido_id,)).rowcount == 1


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


def pedido_reciente(negocio_id, telefono, horas=24):
    """El pedido más reciente de ESTE cliente en las últimas horas (para el comando *estado*).
    Siempre filtra por su propio teléfono: nadie puede ver el pedido de otra persona."""
    with db() as con:
        return con.execute("SELECT * FROM pedidos WHERE negocio_id=? AND telefono=? AND creado >= ?"
                           " ORDER BY id DESC LIMIT 1", (negocio_id, telefono, hace_utc(hours=horas))).fetchone()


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
        for tabla in ("pedidos", "sesiones", "agotados", "ingredientes_agotados", "pausas", "pide_persona", "cupones", "cupones_usados",
                      "sellos", "calificaciones", "fudo_envios", "cierres", "cartas"):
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
                if not cur.rowcount:
                    return None
                beneficio_ok = cancelado or _volver_a_cobrar_beneficios(con, pedido)
                return {"pedido": pedido, "estado": "REVISAR", "tardio": False, "beneficio_ok": beneficio_ok}
            # El dinero llegó, aunque tarde o tras un rechazo previo (el cliente pudo reintentar
            # con el mismo link): nunca se ignora, pero se confirma con el cliente antes de despachar
            tardio = pedido["estado_pago"] != "PENDIENTE" or cancelado
            cur = con.execute("UPDATE pedidos SET estado_pago='APROBADO', wompi_id=?, pagado=?, pago_tardio=?,"
                              " por_devolver=? WHERE id=? AND estado_pago!='APROBADO'",
                              (wompi_id, ahora_utc(), int(tardio), int(cancelado), pedido["id"]))
            if cur.rowcount == 0:
                return None
            # Un pedido cancelado no sale (se devuelve la plata): ahí el cupón y los sellos se quedan devueltos
            beneficio_ok = cancelado or _volver_a_cobrar_beneficios(con, pedido)
            return {"pedido": pedido, "estado": "APROBADO", "tardio": tardio, "beneficio_ok": beneficio_ok}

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
            f"SELECT * FROM pedidos WHERE negocio_id=? AND (estado_pago IN {_sql_en(ESPERANDO_PAGO)} OR creado >= ?"
            " OR para >= ?) AND estado_pago NOT IN ('EXPIRADO', 'RECHAZADO')"
            " AND entrega IS NOT 'CANCELADO' AND entrega IS NOT 'ENTREGADO'"
            " ORDER BY id DESC LIMIT ?", (negocio_id, hace_utc(hours=12), hace_utc(hours=2), limite)).fetchall()


def marcar_entrega(negocio_id, pedido_id, entrega, sumar_sello=False):
    """EN_CAMINO solo para pedidos pagados (o en efectivo) que aún no salen; ENTREGADO para pedidos pagados
    que no estén entregados ni cancelados; CANCELADO para cualquiera que no esté cancelado ni entregado.
    Con ENTREGADO y sumar_sello, el cliente gana un sello en la MISMA transacción: como el UPDATE solo pasa
    una vez por pedido, nunca se suman dos sellos por el mismo pedido. Devuelve True si cambió algo."""
    with db() as con:
        if entrega == "EN_CAMINO":
            cur = con.execute(
                "UPDATE pedidos SET entrega='EN_CAMINO', despachado=? WHERE id=? AND negocio_id=? AND entrega IS NULL"
                f" AND estado_pago IN {_sql_en(VENDIDO)}", (ahora_utc(), pedido_id, negocio_id))
        elif entrega == "ENTREGADO":
            cur = con.execute(
                "UPDATE pedidos SET entrega='ENTREGADO', entregado=? WHERE id=? AND negocio_id=?"
                f" AND (entrega IS NULL OR entrega='EN_CAMINO') AND estado_pago IN {_sql_en(VENDIDO)}",
                (ahora_utc(), pedido_id, negocio_id))
            if cur.rowcount == 1 and sumar_sello:
                telefono = con.execute("SELECT telefono FROM pedidos WHERE id=?", (pedido_id,)).fetchone()["telefono"]
                if not telefono.startswith("borrado-"):
                    _sumar_sellos(con, negocio_id, cliente_huella(negocio_id, telefono), 1)
        else:
            cur = con.execute("UPDATE pedidos SET entrega='CANCELADO' WHERE id=? AND negocio_id=?"
                              " AND (entrega IS NULL OR entrega='EN_CAMINO')", (pedido_id, negocio_id))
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


# ---------------------------------------------------------------- envíos a Fudo (bandeja de salida)
# Estados: PENDIENTE (por enviar o reintentar) -> ENVIANDO (un proceso lo está mandando) -> ENVIADO.
# ERROR: Fudo lo rechazó (p. ej. un producto sin código de Fudo); no se reintenta solo.
# DUDOSO: se cortó la conexión DESPUÉS de mandarlo; pudo quedar creado en Fudo, así que no se reintenta solo
#         (reintentar podría duplicar la venta): el dueño revisa Fudo y decide.
# MANUAL: el dueño dijo que ya está en Fudo (lo pasó a mano).
FUDO_ESTADOS_CERRADOS = ("ENVIADO", "MANUAL")


def encolar_fudo(negocio_id, pedido_id):
    """Deja el pedido en la bandeja de salida. Si ya estaba, no hace nada: nunca hay dos envíos del mismo pedido.
    Devuelve True si quedó en la bandeja por primera vez."""
    with db() as con:
        return con.execute("INSERT OR IGNORE INTO fudo_envios (pedido_id, negocio_id, estado, proximo, actualizado)"
                           " VALUES (?, ?, 'PENDIENTE', ?, ?)",
                           (pedido_id, negocio_id, ahora_utc(), ahora_utc())).rowcount == 1


def reclamar_envios_fudo(negocio_id, limite=20):
    """Toma los envíos que toca hacer ahora y los marca ENVIANDO. El UPDATE con "AND estado='PENDIENTE'" hace
    que, con varios procesos del servidor, cada envío lo tome uno solo. Devuelve los pedidos reclamados."""
    reclamados = []
    with db() as con:
        candidatos = con.execute("SELECT pedido_id FROM fudo_envios WHERE negocio_id=? AND estado='PENDIENTE'"
                                 " AND proximo <= ? ORDER BY pedido_id LIMIT ?",
                                 (negocio_id, ahora_utc(), limite)).fetchall()
        for c in candidatos:
            if con.execute("UPDATE fudo_envios SET estado='ENVIANDO', intentos=intentos+1, actualizado=?"
                           " WHERE pedido_id=? AND estado='PENDIENTE'", (ahora_utc(), c["pedido_id"])).rowcount:
                reclamados.append(con.execute("SELECT * FROM pedidos WHERE id=?", (c["pedido_id"],)).fetchone())
    return [p for p in reclamados if p is not None]


def resultado_envio_fudo(pedido_id, estado, error=None, venta_fudo=None, espera_segundos=0):
    """Guarda cómo terminó un intento. Con PENDIENTE, el siguiente intento será en "espera_segundos"."""
    with db() as con:
        con.execute("UPDATE fudo_envios SET estado=?, error=?, venta_fudo=COALESCE(?, venta_fudo), proximo=?,"
                    " actualizado=? WHERE pedido_id=?",
                    (estado, (error or "")[:300] or None, venta_fudo, hace_utc(seconds=-espera_segundos),
                     ahora_utc(), pedido_id))


def intentos_fudo(pedido_id):
    with db() as con:
        fila = con.execute("SELECT intentos FROM fudo_envios WHERE pedido_id=?", (pedido_id,)).fetchone()
    return fila["intentos"] if fila else 0


def envios_fudo_trabados(minutos=5):
    """Envíos que quedaron en ENVIANDO (el proceso se cayó a mitad de camino) se pasan a DUDOSO: no se sabe si
    llegaron a Fudo. Devuelve los que cambiaron, para avisarle al dueño."""
    with db() as con:
        trabados = con.execute("SELECT * FROM fudo_envios WHERE estado='ENVIANDO' AND actualizado < ?",
                               (hace_utc(minutes=minutos),)).fetchall()
        cambiados = []
        for t in trabados:
            if con.execute("UPDATE fudo_envios SET estado='DUDOSO', error=?, actualizado=? WHERE pedido_id=?"
                           " AND estado='ENVIANDO'", ("El envío se interrumpió: revisa si quedó en Fudo.",
                                                     ahora_utc(), t["pedido_id"])).rowcount:
                cambiados.append(t)
    return cambiados


def negocios_con_envios_fudo():
    with db() as con:
        return [f["negocio_id"] for f in con.execute(
            "SELECT DISTINCT negocio_id FROM fudo_envios WHERE estado='PENDIENTE' AND proximo <= ?", (ahora_utc(),))]


def envio_fudo(negocio_id, pedido_id):
    with db() as con:
        return con.execute("SELECT * FROM fudo_envios WHERE pedido_id=? AND negocio_id=?",
                           (pedido_id, negocio_id)).fetchone()


def envios_fudo_de(negocio_id, pedido_ids):
    """{pedido_id: fila} para mostrar el estado de Fudo de varios pedidos en el panel."""
    ids = list(pedido_ids)
    if not ids:
        return {}
    marcas = ",".join("?" * len(ids))
    with db() as con:
        filas = con.execute(f"SELECT * FROM fudo_envios WHERE negocio_id=? AND pedido_id IN ({marcas})",
                            [negocio_id, *ids]).fetchall()
    return {f["pedido_id"]: f for f in filas}


def decidir_envio_fudo(negocio_id, pedido_id, accion):
    """El dueño decide sobre un envío con problema (ERROR o DUDOSO):
    "reenviar" -> vuelve a PENDIENTE; "manual" -> ya está en Fudo (lo pasó a mano). True si cambió algo."""
    nuevo = "PENDIENTE" if accion == "reenviar" else "MANUAL"
    with db() as con:
        return con.execute("UPDATE fudo_envios SET estado=?, error=NULL, proximo=?, actualizado=? WHERE pedido_id=?"
                           " AND negocio_id=? AND estado IN ('ERROR', 'DUDOSO')",
                           (nuevo, ahora_utc(), ahora_utc(), pedido_id, negocio_id)).rowcount == 1


# ---------------------------------------------------------------- cierres de zonas
def cerrar(negocio_id, clave, valor=None, hasta_utc=None):
    """Cierra un barrio ("zona:3") o pone un límite de distancia ("limite_km", valor=km), hasta una hora o sin fin.
    Si ya estaba cerrado, se reemplaza (así se puede cambiar la hora)."""
    with db() as con:
        con.execute("INSERT INTO cierres (negocio_id, clave, valor, hasta) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(negocio_id, clave) DO UPDATE SET valor=excluded.valor, hasta=excluded.hasta",
                    (negocio_id, clave, valor, hasta_utc))


def abrir(negocio_id, clave):
    """True si había algo cerrado con esa clave."""
    with db() as con:
        return con.execute("DELETE FROM cierres WHERE negocio_id=? AND clave=?", (negocio_id, clave)).rowcount == 1


def cierres_vigentes(negocio_id):
    """{clave: fila} de lo que está cerrado AHORA. Los que ya vencieron se borran solos."""
    ahora = ahora_utc()
    with db() as con:
        con.execute("DELETE FROM cierres WHERE negocio_id=? AND hasta IS NOT NULL AND hasta <= ?", (negocio_id, ahora))
        return {f["clave"]: f for f in con.execute("SELECT * FROM cierres WHERE negocio_id=?", (negocio_id,))}
