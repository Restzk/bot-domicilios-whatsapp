"""
RESPALDO A MANO: python respaldo.py
El bot ya hace una copia de seguridad solo, todos los días (ver bot/tareas.py). Este comando sirve para
hacer una copia extra cuando quieras, por ejemplo antes de un cambio grande o para descargarla.
La lógica de la copia está en bot/respaldos.py.
"""
import sys

from bot.respaldos import respaldar

if __name__ == "__main__":
    try:
        print(f"Copia guardada en {respaldar()}")
    except Exception as e:
        sys.exit(f"No se pudo hacer la copia: {e}")
