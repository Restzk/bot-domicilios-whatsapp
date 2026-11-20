"""
ZONAS: a dónde se entrega AHORA y cuánto cuesta.
- Por barrio: las zonas de siempre, cada una con su precio, su pedido mínimo y (opcional) su horario de entrega.
- Por distancia: si el restaurante puso su ubicación y precios por km, el cliente manda su ubicación de WhatsApp
  y se le cobra según qué tan lejos está (ver calculos.tramo_km).
- Cierres del dueño: "cerrar zona 3", "cerrar zona 3 hasta 22:00" o "limite 4 km" (tabla "cierres").
Todo se revisa dos veces: al elegir la zona y al confirmar el pedido (la zona pudo cerrarse mientras pedía).
Si el pedido es programado, se revisa a la hora para la que es, no la de ahora.
"""
import re
from datetime import datetime, timedelta, timezone

from . import db
from .calculos import POR_GPS, plata, tramo_km, usa_gps

HORA = "%H:%M"


def en_rango(rango, momento):
    """¿La hora de "momento" está dentro de ("11:00", "21:00")? Admite rangos que pasan la medianoche
    ("22:00", "02:00"). Si abre y cierra a la misma hora, es todo el día."""
    desde, hasta = rango
    hora = momento.strftime(HORA)
    if desde == hasta:
        return True
    if desde < hasta:
        return desde <= hora < hasta
    return hora >= desde or hora < hasta


def _hora_de(utc_iso, momento):
    """"2026-11-18T03:00:00+00:00" -> "10:00 p. m." en la hora del negocio (la de "momento")."""
    local = datetime.fromisoformat(utc_iso).astimezone(momento.tzinfo)
    return local.strftime("%I:%M").lstrip("0") + (" a. m." if local.hour < 12 else " p. m.")


def disponible(negocio_id, negocio, zona, momento, km=None, cierres=None):
    """(True, "") si se puede entregar ahí a esa hora, o (False, el porqué en palabras del cliente).
    zona: el número del barrio, o POR_GPS con los km."""
    cierres = db.cierres_vigentes(negocio_id) if cierres is None else cierres
    if zona == POR_GPS:
        tramo = tramo_km(negocio, km) if usa_gps(negocio) else None
        if tramo is None:
            maximo = max((t["hasta"] for t in negocio.get("tarifas_km") or []), default=0)
            return False, f"estás a {km_texto(km)} y solo llegamos hasta {km_texto(maximo)}"
        limite = cierres.get("limite_km")
        if limite and km > limite["valor"]:
            hasta = f" (hasta las {_hora_de(limite['hasta'], momento)})" if limite["hasta"] else ""
            return False, f"por ahora solo entregamos hasta {km_texto(limite['valor'])}{hasta}"
        rango = tramo.get("horario")
    else:
        datos = negocio["zonas"].get(zona)
        if datos is None:
            return False, "esa zona ya no existe"
        cierre = cierres.get(f"zona:{zona}")
        if cierre:
            hasta = f" hasta las {_hora_de(cierre['hasta'], momento)}" if cierre["hasta"] else " por ahora"
            return False, f"no estamos enviando ahí{hasta}"
        rango = datos.get("horario")
    if rango and not en_rango(rango, momento):
        return False, f"ahí solo entregamos de {rango[0]} a {rango[1]}"
    return True, ""


def km_texto(km):
    return f"{km:.1f} km".replace(".", ",").replace(",0 km", " km")


def texto_zonas(negocio_id, negocio, momento, con_recoger=False):
    """La pregunta "¿a qué zona va?", con las zonas cerradas tachadas y el porqué."""
    cierres = db.cierres_vigentes(negocio_id)
    lineas = ["📍 ¿A qué zona va el domicilio?", ""]
    if usa_gps(negocio):
        lineas += ["📎 Toca el clip y manda tu *Ubicación*: calculamos el domicilio según la distancia.",
                   "O elige tu barrio:", ""]
    for num, z in negocio["zonas"].items():
        abierta, motivo = disponible(negocio_id, negocio, num, momento, cierres=cierres)
        if abierta:
            lineas.append(f"{num}. {z['nombre']} - domicilio {plata(z['costo'])} (pedido mínimo {plata(z['minimo'])})")
        else:
            lineas.append(f"{num}. ~{z['nombre']}~ - no disponible: {motivo}")
    lineas += ["", "Escribe el *número* de tu zona."]
    if con_recoger:
        lineas.append("🏃 O escribe *recoger* para recogerlo en el local, sin domicilio.")
    return "\n".join(lineas)


def proxima_hora(texto, momento):
    """"22:00" o "10 pm" -> la próxima vez que sea esa hora (hoy, o mañana si ya pasó), en UTC. None si no es hora."""
    m = re.fullmatch(r"([0-9]{1,2})(?:[:.]([0-9]{2}))? *(am|pm|a\.? ?m\.?|p\.? ?m\.?)?", texto.strip().lower())
    if not m:
        return None
    hora, minuto, ampm = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ampm:
        if not 1 <= hora <= 12:
            return None
        hora = hora % 12 + (12 if ampm.startswith("p") else 0)
    if hora > 23 or minuto > 59:
        return None
    destino = momento.replace(hour=hora, minute=minuto, second=0, microsecond=0)
    if destino <= momento:
        destino += timedelta(days=1)
    return destino.astimezone(timezone.utc).isoformat(timespec="seconds")
