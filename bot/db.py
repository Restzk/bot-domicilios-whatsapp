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
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from . import config


def ahora_utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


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
        # Columnas nuevas: se agregan también a bases creadas con una versión anterior del bot
        for columna in ("notas TEXT", "ubicacion TEXT", "entrega TEXT", "despachado TEXT"):
            _agregar_columna(con, "pedidos", columna)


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
            limite = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(timespec="seconds")
            con.execute("DELETE FROM mensajes WHERE recibido < ?", (limite,))
            con.execute("DELETE FROM sesiones WHERE actualizado < ?", (limite,))
        return cur.rowcount == 1


def mensajes_recientes(telefono, segundos=60):
    """Cuántos mensajes mandó este número en el último minuto (para frenar a quien hace spam)."""
    limite = (datetime.now(timezone.utc) - timedelta(seconds=segundos)).isoformat(timespec="seconds")
    with db() as con:
        return con.execute("SELECT COUNT(*) FROM mensajes WHERE telefono=? AND recibido >= ?",
                           (telefono, limite)).fetchone()[0]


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
    limite = (datetime.now(timezone.utc) - timedelta(minutes=config.SESION_MINUTOS)).isoformat(timespec="seconds")
    with db() as con:
        fila = con.execute("SELECT datos, actualizado FROM sesiones WHERE negocio_id=? AND telefono=?",
                           (negocio_id, telefono)).fetchone()
    if fila is None or fila["actualizado"] < limite:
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
                 notas=None, ubicacion=None):
    """Guarda el pedido confirmado y devuelve su id."""
    with db() as con:
        cur = con.execute(
            "INSERT INTO pedidos (negocio_id, telefono, nombre, direccion, zona, items, total,"
            " metodo_pago, estado_pago, referencia, notas, ubicacion, creado) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (negocio_id, telefono, nombre, direccion, zona, json.dumps(items, ensure_ascii=False),
             total, metodo_pago, estado_pago, referencia, notas, ubicacion, ahora_utc()))
        return cur.lastrowid


def estado_pedido(pedido_id):
    with db() as con:
        fila = con.execute("SELECT estado_pago FROM pedidos WHERE id=?", (pedido_id,)).fetchone()
    return fila["estado_pago"] if fila else None


def transferencia_pendiente(negocio_id, telefono):
    """El pedido por transferencia más reciente de este cliente que aún no se paga (o None)."""
    with db() as con:
        return con.execute(
            "SELECT * FROM pedidos WHERE negocio_id=? AND telefono=? AND metodo_pago='transferencia'"
            " AND estado_pago='PENDIENTE' ORDER BY id DESC LIMIT 1", (negocio_id, telefono)).fetchone()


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
    Solo cambia pedidos que están esperando decisión. Devuelve True si cambió algo."""
    pagado = ahora_utc() if estado == "APROBADO" else None
    with db() as con:
        cur = con.execute(
            "UPDATE pedidos SET estado_pago=?, pagado=? WHERE id=? AND negocio_id=?"
            " AND estado_pago IN ('PENDIENTE', 'REVISAR')", (estado, pagado, pedido_id, negocio_id))
        return cur.rowcount == 1


def pedidos_por_atender(negocio_id, limite=15):
    """Lo que el dueño tiene que mirar: pagos por verificar y pedidos de las últimas 12 horas."""
    desde = (datetime.now(timezone.utc) - timedelta(hours=12)).isoformat(timespec="seconds")
    with db() as con:
        return con.execute(
            "SELECT * FROM pedidos WHERE negocio_id=? AND (estado_pago IN ('PENDIENTE', 'REVISAR') OR creado >= ?)"
            " AND estado_pago NOT IN ('EXPIRADO', 'RECHAZADO') AND entrega IS NOT 'CANCELADO'"
            " ORDER BY id DESC LIMIT ?", (negocio_id, desde, limite)).fetchall()


def marcar_entrega(negocio_id, pedido_id, entrega):
    """EN_CAMINO solo para pedidos pagados (o en efectivo) que aún no salen; CANCELADO para cualquiera
    que no esté ya cancelado. Devuelve True si cambió algo."""
    with db() as con:
        if entrega == "EN_CAMINO":
            cur = con.execute(
                "UPDATE pedidos SET entrega='EN_CAMINO', despachado=? WHERE id=? AND negocio_id=? AND entrega IS NULL"
                " AND estado_pago IN ('CONTRA_ENTREGA', 'APROBADO')", (ahora_utc(), pedido_id, negocio_id))
        else:
            cur = con.execute("UPDATE pedidos SET entrega='CANCELADO' WHERE id=? AND negocio_id=?"
                              " AND entrega IS NOT 'CANCELADO'", (pedido_id, negocio_id))
        return cur.rowcount == 1


def pedidos_desde(negocio_id, desde_utc):
    """Pedidos creados desde una fecha (texto ISO en UTC), para el resumen de ventas."""
    with db() as con:
        return con.execute("SELECT * FROM pedidos WHERE negocio_id=? AND creado >= ? ORDER BY id",
                           (negocio_id, desde_utc)).fetchall()
