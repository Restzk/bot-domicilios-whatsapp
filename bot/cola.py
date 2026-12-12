"""
COLA: trabajo en segundo plano para que el servidor le responda a Meta al instante.
Meta reenvía el aviso si tardamos, y mandar un WhatsApp (o reenviar una imagen) puede tardar segundos.

Hay varias filas, cada una con un solo trabajador. Todo lo de un mismo cliente cae siempre en la
misma fila, así sus mensajes se procesan en orden (un "2" no se adelanta a un "1"), mientras que
clientes distintos se atienden en paralelo.

Límite honesto: la cola vive en la memoria del proceso. Si el servidor se reinicia con mensajes en
espera, esos se pierden. Para mucho volumen conviene una cola externa (Redis + un trabajador aparte).
En las pruebas (COLA_SINCRONA=1) todo corre en el momento, para poder revisar el resultado.
"""
import logging
import os
import zlib
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger("domicilios")
FILAS = 4
_filas = []


def _seguro(funcion, *args):
    try:
        funcion(*args)
    except Exception:
        # Un error con un cliente nunca debe tumbar la fila ni afectar a los demás
        log.exception("Error en un trabajo de la cola (%s)", getattr(funcion, "__name__", funcion))


def _fila(clave):
    if not _filas:
        _filas.extend(ThreadPoolExecutor(max_workers=1, thread_name_prefix=f"cola-{i}") for i in range(FILAS))
    return _filas[zlib.crc32(str(clave).encode()) % FILAS]


def encolar(clave, funcion, *args):
    """Ejecuta funcion(*args) en segundo plano, en la fila que le toca a "clave" (normalmente el teléfono)."""
    if os.environ.get("COLA_SINCRONA") == "1":
        _seguro(funcion, *args)
        return
    _fila(clave).submit(_seguro, funcion, *args)


def ejecutar_y_esperar(clave, funcion, *args, timeout=20):
    """Como encolar, pero espera el resultado y lo devuelve (si falla, lanza el error). Sirve para que lo que llega por
    la web (la carta) pase por la MISMA fila que los mensajes de WhatsApp de ese cliente: nunca se pisan."""
    if os.environ.get("COLA_SINCRONA") == "1":
        return funcion(*args)
    return _fila(clave).submit(funcion, *args).result(timeout=timeout)


# Tras un fork (gunicorn con --preload) las filas heredadas apuntan a hilos que no existen en el hijo: los trabajos
# se encolarían y nadie los correría jamás. Se descartan para que el hijo cree las suyas.
if hasattr(os, "register_at_fork"):  # solo existe en Linux/Mac; Windows no hace fork
    os.register_at_fork(after_in_child=_filas.clear)
