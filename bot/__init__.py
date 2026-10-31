"""Bot de domicilios por WhatsApp. Al importar el paquete se crean las tablas si no existen
y se cargan los negocios desde la base de datos."""
from . import db, negocios

db.iniciar_db()
negocios.cargar()
