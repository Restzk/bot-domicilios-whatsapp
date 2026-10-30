"""
SIMULADOR: conversa con el bot desde la terminal, sin WhatsApp ni cuenta de Meta.
  python simulador.py
  python simulador.py --hora "2026-10-23 19:00"     (para probar horarios)
  python simulador.py --negocio don-mario
Escribe un mensaje que empiece con "!" para hablar como el dueño: !pedidos, !pagado 3, !salio 3, !resumen ...
Escribe "@4.6097,-74.0817" para mandar una ubicación como si fuera el clip de WhatsApp.
"""
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from bot import config, dueno, flujo


def valor_de(opcion, defecto=None):
    return sys.argv[sys.argv.index(opcion) + 1] if opcion in sys.argv else defecto


def main():
    negocio_id = valor_de("--negocio", "don-mario")
    negocio = config.NEGOCIOS[negocio_id]
    ahora = None
    if "--hora" in sys.argv:
        zona = ZoneInfo(negocio["zona_horaria"])
        ahora = datetime.strptime(valor_de("--hora"), "%Y-%m-%d %H:%M").replace(tzinfo=zona)
        print(f"Hora simulada: {ahora:%A %Y-%m-%d %H:%M}")
    print(f"Simulador de {negocio['nombre']} (Ctrl+C para salir).\n")
    while True:
        try:
            texto = input("Cliente > ")
        except (EOFError, KeyboardInterrupt):
            break
        if texto.startswith("@") and "," in texto:
            lat, lon = texto[1:].split(",", 1)
            print("\nBot >", flujo.recibir_ubicacion(negocio_id, "573001234567", lat.strip(), lon.strip()), "\n")
            continue
        if texto.startswith("!"):
            resultado = dueno.manejar(negocio_id, negocio, texto[1:], ahora)
            if resultado is None:
                print("\nBot (al dueño) > No es un comando. Escribe !ayuda\n")
                continue
            respuesta, avisos = resultado
            for tel, aviso in avisos:
                print(f"\nBot (al cliente {tel}) > {aviso}")
            print("\nBot (al dueño) >", respuesta, "\n")
            continue
        print("\nBot >", flujo.handle_message(negocio_id, "573001234567", texto, ahora), "\n")


if __name__ == "__main__":
    main()
