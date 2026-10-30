"""
BASE DE DATOS (SQLite): dos tablas.
  pedidos   -> cada pedido confirmado y el estado de su pago
  sesiones  -> en qué paso va cada cliente (así no se pierde al reiniciar el servidor)

Estados de pago de un pedido:
  CONTRA_ENTREGA  efectivo, se cobra al entregar
  PENDIENTE       esperando la transferencia o el pago del link
  APROBADO        Wompi aprobó el pago
  RECHAZADO       Wompi rechazó o canceló el pago
  EXPIRADO        el link venció sin pago
  REVISAR         llegó un pago con un monto distinto al del pedido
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
def crear_pedido(negocio_id, telefono, nombre, direccion, zona, items, total, metodo_pago, estado_pago, referencia):
    """Guarda el pedido confirmado y devuelve su id."""
    with db() as con:
        cur = con.execute(
            "INSERT INTO pedidos (negocio_id, telefono, nombre, direccion, zona, items, total,"
            " metodo_pago, estado_pago, referencia, creado) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (negocio_id, telefono, nombre, direccion, zona, json.dumps(items, ensure_ascii=False),
             total, metodo_pago, estado_pago, referencia, ahora_utc()))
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
            " AND estado_pago NOT IN ('EXPIRADO', 'RECHAZADO') ORDER BY id DESC LIMIT ?",
            (negocio_id, desde, limite)).fetchall()
