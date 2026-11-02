"""
RESPALDOS: copia de seguridad de la base de datos (pedidos, menús, configuración de los restaurantes).
El bot la hace solo una vez al día (ver tareas.py); también se puede hacer a mano con `python respaldo.py`.

Usa la función de copia de SQLite, que es segura aunque el bot esté recibiendo pedidos en ese momento
(copiar el archivo a mano mientras se escribe en él puede dejar una copia dañada).
Guarda las últimas RESPALDOS_A_GUARDAR copias y borra las más viejas.
Ojo: las copias tienen datos personales de los clientes. Nunca las subas a GitHub (están en .gitignore)
y, si las sacas del servidor, guárdalas en un lugar privado.
"""
import os
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from . import config


def respaldar(origen=None, carpeta=None, guardar=None):
    """Crea una copia y devuelve su ruta. Borra las copias más viejas que las últimas "guardar"."""
    origen = origen or config.DB_PATH
    carpeta = Path(carpeta or os.environ.get("RESPALDOS_DIR", "respaldos"))
    guardar = guardar or int(os.environ.get("RESPALDOS_A_GUARDAR", "14"))
    carpeta.mkdir(parents=True, exist_ok=True)
    destino = carpeta / f"pedidos-{datetime.now():%Y%m%d-%H%M%S}.db"
    # closing(): "with sqlite3.connect()" solo confirma cambios, no cierra (y en Windows un archivo abierto no se borra)
    with closing(sqlite3.connect(origen)) as fuente, closing(sqlite3.connect(destino)) as copia:
        fuente.backup(copia)
        copia_ok = copia.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    if not copia_ok:
        destino.unlink()
        raise RuntimeError("La copia salió dañada; se borró. Revisa el disco del servidor.")
    for vieja in sorted(carpeta.glob("pedidos-*.db"))[:-guardar]:
        vieja.unlink()
    return destino
