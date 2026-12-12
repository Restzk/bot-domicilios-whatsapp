"""
TAREAS: trabajo que el bot hace solo, sin que nadie escriba, mientras el servidor está prendido.
  - Cada CADA_CUANTO segundos: marca como vencidos los links de pago que ya expiraron, y reintenta los pedidos que
    no pudieron llegar a Fudo (o avisa de los que se quedaron a medio camino).
  - Una vez al día, desde la HORA_RESPALDO (hora de Colombia): copia de seguridad de la base.
  - Cada vuelta: recordarle al dueño los pedidos programados que empiezan pronto.
  - Los lunes desde las HORA_REPORTE: el reporte semanal de ventas a cada dueño.

Va por dentro del bot porque en Render o Railway una tarea programada aparte (Cron Job) no puede leer
el disco del bot. Si el servidor tiene varios procesos, la base decide quién hace el respaldo del día
(db.reclamar_tarea), así nunca se hace dos veces. Si falla, se vuelve a intentar en la siguiente vuelta,
y /salud avisa si lleva más de DIAS_SIN_RESPALDO sin hacerse (para que el monitor te mande una alerta).
"""
import logging
import os
import sys
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import config, db, dueno, fudo, notificaciones, pagos, respaldos

log = logging.getLogger("domicilios")
CADA_CUANTO = 60               # segundos entre vueltas (los reintentos de Fudo no deben esperar mucho)
RECORDAR_ANTES = 40            # minutos antes de un pedido programado se le recuerda al dueño
HORA_REPORTE = 8               # el reporte semanal sale los lunes desde las 8 a. m.
DIAS_SIN_RESPALDO = 2          # más que esto sin copia de seguridad = /salud responde error
_hilo = None


def _ahora():
    return datetime.now(ZoneInfo(os.environ.get("ZONA_HORARIA", "America/Bogota")))


def recordar_programados():
    """Avisa al dueño de los pedidos programados que empiezan dentro de RECORDAR_ANTES minutos.
    marcar_recordado solo deja pasar a un proceso: el aviso nunca sale dos veces."""
    for pedido in db.programados_por_recordar(RECORDAR_ANTES):
        negocio = config.NEGOCIOS.get(pedido["negocio_id"])
        if negocio and db.marcar_recordado(pedido["id"]):
            notificaciones.recordar_programado(negocio, pedido)


def reportes_semanales(ahora):
    """Cada lunes desde las HORA_REPORTE, a cada dueño le llega su reporte de la semana (una vez por negocio)."""
    if ahora.weekday() != 0 or ahora.hour < HORA_REPORTE:
        return
    for negocio_id, negocio in list(config.NEGOCIOS.items()):
        if not negocio.get("dueno_telefono") or negocio.get("reporte_semanal") is False:
            continue
        if db.reclamar_tarea(f"reporte:{negocio_id}", ahora.date().isoformat()):
            notificaciones.reporte_semanal(negocio, dueno.reporte_semanal(negocio_id, negocio))


def una_vuelta(ahora=None):
    """Lo que se hace en cada vuelta. Devuelve la ruta del respaldo si le tocó hacerlo hoy, o None."""
    ahora = ahora or _ahora()
    pagos.expirar_pedidos_vencidos()
    for tarea in (recordar_programados, lambda: reportes_semanales(ahora), fudo.revisar_bandeja):
        try:  # si una falla, las demás (y el respaldo) siguen
            tarea()
        except Exception:
            log.exception("Error en una tarea automática")
    if ahora.hour < int(os.environ.get("RESPALDO_HORA", "4")):
        return None
    hoy, anterior = ahora.date().isoformat(), db.ultima_vez("respaldo") or ""
    if not db.reclamar_tarea("respaldo", hoy):
        return None  # ya se hizo hoy (este proceso u otro)
    try:
        ruta = respaldos.respaldar()
    except Exception:
        db.soltar_tarea("respaldo", hoy, anterior)  # se reintenta en la siguiente vuelta
        log.exception("Falló el respaldo diario de la base de datos")
        return None
    log.info("Respaldo diario guardado en %s", ruta)
    return ruta


def respaldo_atrasado(ahora=None):
    """True si ya hubo respaldos pero el último es de hace más de DIAS_SIN_RESPALDO días."""
    ultima = db.ultima_vez("respaldo")
    if not ultima:
        return False  # recién publicado: todavía no ha tocado el primero
    limite = ((ahora or _ahora()) - timedelta(days=DIAS_SIN_RESPALDO)).date().isoformat()
    return ultima < limite


def _ciclo():
    while True:
        try:
            una_vuelta()
        except Exception:
            log.exception("Error en las tareas automáticas")
        time.sleep(CADA_CUANTO)


def bajo_gunicorn():
    """True si este proceso lo lanzó gunicorn. Ahí el hilo NO se arranca al importar app.py: con --preload (o la
    variable GUNICORN_CMD_ARGS) gunicorn importa la app en el proceso maestro y luego hace fork del worker. Un hilo
    vivo en ese momento puede dejar un candado cerrado que el worker hereda y nadie abre jamás: el servidor
    acepta conexiones y no responde. Por eso en gunicorn lo arranca el worker (gunicorn.conf.py y, de respaldo,
    la primera visita)."""
    return "gunicorn" in os.path.basename(sys.argv[0])


def iniciar():
    """Arranca las tareas en segundo plano (una sola vez por proceso). Se apagan con TAREAS_AUTOMATICAS=0."""
    global _hilo
    if os.environ.get("TAREAS_AUTOMATICAS", "1") != "1" or (_hilo and _hilo.is_alive()):
        return
    _hilo = threading.Thread(target=_ciclo, name="tareas", daemon=True)
    _hilo.start()


def _olvidar_hilo_del_padre():
    global _hilo
    _hilo = None  # el hilo no se copia al hijo en un fork: este proceso debe arrancar el suyo


if hasattr(os, "register_at_fork"):  # solo existe en Linux/Mac; Windows no hace fork
    os.register_at_fork(after_in_child=_olvidar_hilo_del_padre)
