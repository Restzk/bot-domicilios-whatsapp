"""
ANTISPAM: frena a quien manda demasiados mensajes (un bot, alguien jugando, o un ataque para gastar
mensajes de WhatsApp del restaurante). La usan la entrada real de WhatsApp (app.py) y la demostración.

Dos límites, porque protegen de cosas distintas:
  - RÁFAGA: más de MAX_EN_RAFAGA mensajes en VENTANA_RAFAGA segundos. Una persona que hace un pedido de verdad
    no escribe tan rápido; esto corta en seco a quien pega o repite mensajes sin parar.
  - POR MINUTO: más de MAX_POR_MINUTO mensajes en 60 segundos, para quien manda despacio pero sin descanso.
Mientras se pase de alguno, sus mensajes se ignoran (el bot no responde). El dueño del negocio no tiene límite.
"""
from . import db

MAX_EN_RAFAGA = 8
VENTANA_RAFAGA = 10   # segundos
MAX_POR_MINUTO = 20


def es_spam(telefono):
    """True si este número se pasó de alguno de los dos límites. Cuenta los mensajes ya registrados con
    db.mensaje_nuevo, incluido el que acaba de llegar."""
    return (db.mensajes_recientes(telefono, VENTANA_RAFAGA) > MAX_EN_RAFAGA
            or db.mensajes_recientes(telefono, 60) > MAX_POR_MINUTO)
