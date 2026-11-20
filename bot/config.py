"""
CONFIGURACIÓN general del bot y el negocio de EJEMPLO.
Los negocios de verdad viven en la base de datos (ver negocios.py): este NEGOCIOS solo se copia a la
base la primera vez que arranca, cuando todavía está vacía. Después se edita desde el panel web, y un
restaurante nuevo se agrega con `python admin.py nuevo <id> "<Nombre>"`.
"""
import os

try:  # lee las llaves del archivo .env (que NUNCA se sube a GitHub). En el hosting van como variables de entorno.
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

DB_PATH = os.environ.get("DB_PATH", "pedidos.db")
TIEMPO_ENTREGA = "40 minutos"
SESION_MINUTOS = 180  # una conversación sin mensajes por este tiempo se descarta
CHECKOUT_WOMPI = "https://checkout.wompi.co/p/"  # confirma esta URL en el panel de Wompi

MIN_SECRETO = 32  # caracteres mínimos de VERIFY_TOKEN y PANEL_SECRET_KEY


def secreto_debil(valor):
    """True si una llave que eliges tú es corta o se quedó con el texto de ejemplo del .env.example.
    Con PANEL_SECRET_KEY débil, alguien podría fabricar la cookie de sesión y entrar al panel sin clave."""
    return not valor or len(valor) < MIN_SECRETO or "pon-aqui" in valor


SALUDOS = ("hola", "menu", "menú", "reiniciar")
DIAS = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
NOMBRE_PAGO = {
    "efectivo": "Efectivo",
    "tarjeta_entrega": "Tarjeta al recibir (datáfono)",
    "qr_entrega": "QR o Bre-B al recibir",
    "transferencia": "Transferencia",
    "link": "Link de pago (tarjeta / PSE / Nequi)",
}
# Se pagan cuando el pedido llega (o en la caja, si lo recoge): el pedido se confirma de una vez y no hay pasarela
# ni comisión en línea. El bot NUNCA pide datos de tarjeta: el pago siempre pasa en el datáfono o en la app del banco.
AL_RECIBIR = ("efectivo", "tarjeta_entrega", "qr_entrega")
COMO_PAGA = {"efectivo": "en efectivo", "tarjeta_entrega": "con tarjeta (el domiciliario lleva datáfono)",
             "qr_entrega": "con QR o Bre-B desde la app de tu banco"}
AVISO_TARJETA = "🔒 Nunca te pediremos datos de tu tarjeta por WhatsApp."

# Horario: {día: (abre, cierra)}, con día 0 = lunes ... 6 = domingo.
# Un día que no aparece es un día cerrado. Formato "HH:MM" (24 horas).
NEGOCIOS = {
    "don-mario": {
        "nombre": "Pizzería Don Mario",
        "emoji": "🍕",
        "prefijo_env": "DONMARIO",  # sus llaves secretas se leen de DONMARIO_WOMPI_PUBLIC, etc.
        "phone_id": os.environ.get("DONMARIO_PHONE_ID", "PHONE_ID_DE_DON_MARIO"),
        "dueno_telefono": os.environ.get("DONMARIO_DUENO_TEL"),  # recibe los avisos y puede usar los comandos
        # Plantilla aprobada en Meta para avisarle al dueño fuera de la ventana de 24 h (ver README)
        "plantilla_aviso": os.environ.get("DONMARIO_PLANTILLA_AVISO"),
        "plantilla_idioma": "es",
        "zona_horaria": "America/Bogota",
        "politica_datos": os.environ.get("DONMARIO_POLITICA_URL"),  # link a la política de datos (Ley 1581)
        "menu": {
            1: {"nombre": "Pizza Margarita", "precio": 28000},
            2: {"nombre": "Pizza Pepperoni", "precio": 32000},
            3: {"nombre": "Hamburguesa clásica", "precio": 22000},
            4: {"nombre": "Papas fritas", "precio": 9000},
            5: {"nombre": "Gaseosa 400ml", "precio": 4500},
        },
        "horario": {
            1: ("11:00", "22:00"),  # martes
            2: ("11:00", "22:00"),
            3: ("11:00", "22:00"),
            4: ("11:00", "23:30"),  # viernes
            5: ("11:00", "23:30"),
            6: ("12:00", "21:00"),  # domingo (lunes cerrado)
        },
        # Cada zona tiene su costo de domicilio y su pedido mínimo
        "zonas": {
            1: {"nombre": "Centro", "costo": 3000, "minimo": 15000},
            2: {"nombre": "Barrio Norte", "costo": 5000, "minimo": 20000},
            3: {"nombre": "Barrio Sur", "costo": 5000, "minimo": 20000},
            4: {"nombre": "Vereda / zona rural", "costo": 9000, "minimo": 35000},
        },
        # Métodos de pago activos. Quita una línea para desactivar ese método.
        "pagos": {
            "efectivo": True,
            "transferencia": "Nequi 300 123 4567 a nombre de Pizzería Don Mario",
            # Link de pago con Wompi: solo se ofrece si las tres llaves están en las variables de entorno
            # DONMARIO_WOMPI_PUBLIC / _INTEGRITY / _EVENTS (prefijo del negocio + nombre de la llave)
            "link": {"minutos_expira": 30},
        },
    },
}
