"""
CONFIGURACIÓN: todo lo que cambia de un negocio a otro vive aquí.
Para vender el bot a otro negocio se agrega otra entrada a NEGOCIOS; el resto del código no se toca.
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

SALUDOS = ("hola", "menu", "menú", "reiniciar")
DIAS = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]
NOMBRE_PAGO = {
    "efectivo": "Efectivo",
    "transferencia": "Transferencia",
    "link": "Link de pago (tarjeta / PSE / Nequi)",
}

# Horario: {día: (abre, cierra)}, con día 0 = lunes ... 6 = domingo.
# Un día que no aparece es un día cerrado. Formato "HH:MM" (24 horas).
NEGOCIOS = {
    "don-mario": {
        "nombre": "Pizzería Don Mario",
        "emoji": "🍕",
        "phone_id": os.environ.get("DONMARIO_PHONE_ID", "PHONE_ID_DE_DON_MARIO"),
        "dueno_telefono": os.environ.get("DONMARIO_DUENO_TEL"),  # recibe los avisos y puede usar los comandos
        # Plantilla aprobada en Meta para avisarle al dueño fuera de la ventana de 24 h (ver README)
        "plantilla_aviso": os.environ.get("DONMARIO_PLANTILLA_AVISO"),
        "plantilla_idioma": "es",
        "zona_horaria": "America/Bogota",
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
            # Link de pago con Wompi: solo se ofrece si las tres claves están configuradas
            "link": {
                "public_key": os.environ.get("DONMARIO_WOMPI_PUBLIC"),
                "integrity_secret": os.environ.get("DONMARIO_WOMPI_INTEGRITY"),
                "events_secret": os.environ.get("DONMARIO_WOMPI_EVENTS"),
                "minutos_expira": 30,
            },
        },
    },
}
