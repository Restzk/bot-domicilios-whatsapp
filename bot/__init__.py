"""Bot de domicilios por WhatsApp. Al importar el paquete se crean las tablas si no existen."""
from . import db

db.iniciar_db()
