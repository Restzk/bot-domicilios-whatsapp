"""HORARIO: saber si el negocio está abierto y mostrar su horario."""
from datetime import datetime
from zoneinfo import ZoneInfo

from . import config


def ahora_en(negocio):
    return datetime.now(ZoneInfo(negocio["zona_horaria"]))


def esta_abierto(negocio, ahora):
    """Admite horarios que pasan de medianoche, p. ej. viernes ("18:00", "02:00"):
    el sábado a la 01:00 sigue contando como el turno del viernes."""
    hora = ahora.strftime("%H:%M")  # "HH:MM" se compara como texto
    hoy = negocio["horario"].get(ahora.weekday())
    if hoy:
        abre, cierra = hoy
        if abre <= hora and (hora < cierra or cierra <= abre):
            return True
    ayer = negocio["horario"].get((ahora.weekday() - 1) % 7)
    if ayer:
        abre, cierra = ayer
        if cierra <= abre and hora < cierra:  # madrugada del turno de ayer
            return True
    return False


def texto_horario(negocio):
    """Agrupa días seguidos con el mismo horario: 'Mar a Jue: 11:00 a 22:00'."""
    grupos = []  # cada grupo: [día_inicial, día_final, rango]
    for d in range(7):
        rango = negocio["horario"].get(d)
        if grupos and grupos[-1][2] == rango:
            grupos[-1][1] = d
        else:
            grupos.append([d, d, rango])
    lineas = []
    for ini, fin, rango in grupos:
        dias = config.DIAS[ini] if ini == fin else f"{config.DIAS[ini]} a {config.DIAS[fin]}"
        lineas.append(f"{dias}: " + (f"{rango[0]} a {rango[1]}" if rango else "cerrado"))
    return "\n".join(lineas)


def mensaje_cerrado(negocio):
    return (f"Hola 👋 Gracias por escribir a {negocio['nombre']}.\n"
            f"Ahora estamos cerrados 😴\n\n"
            f"*Horario de atención*\n{texto_horario(negocio)}\n\n"
            f"Escríbenos cuando estemos abiertos y con gusto tomamos tu pedido.")
