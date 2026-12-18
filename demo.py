"""
DEMOSTRACIÓN (solo un simulador): muestra cómo funciona el bot en el navegador, sin cuentas de Meta ni de Wompi.
No envía WhatsApp reales ni cobra dinero. Sirve para enseñarles el bot a los restaurantes mientras se
tramitan las cuentas de Meta y Wompi que se necesitan para usarlo de verdad.
  python demo.py            abre http://127.0.0.1:5000/demo en tu navegador
  python demo.py 8080       en otro puerto
  python demo.py --sin-abrir   sin abrir el navegador solo
  python demo.py --bambinos    con la carta, los barrios y el nombre de Bambino's (lo demás sigue siendo de mentira)
Para cerrarla: Ctrl+C en esta ventana.

Usa su propia base de datos (demo.db, o demo-<puerto>.db en otro puerto), separada de la del bot real, y empieza
limpia cada vez que la abres.
Nada sale a internet: los mensajes de WhatsApp se ven en la página y el pago es de mentira (pero firmado).
"""
import os
import secrets
import sys
import threading
import webbrowser

PUERTO = next((int(a) for a in sys.argv[1:] if a.isdigit()), 5000)
ABRIR_NAVEGADOR = "--sin-abrir" not in sys.argv

# Todo esto se fija ANTES de cargar el bot, porque el bot lee su configuración al arrancar
os.environ.update({
    "DEMO": "1",
    # Una base por puerto: si hay dos demos abiertas a la vez (p. ej. una vieja que quedó prendida), no se pisan
    # la configuración ni las conversaciones. La del puerto 5000 sigue siendo demo.db.
    "DB_PATH": os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "demo.db" if PUERTO == 5000 else f"demo-{PUERTO}.db"),
    "PANEL_SECRET_KEY": secrets.token_urlsafe(32),  # nueva en cada arranque
    "PANEL_COOKIE_SEGURA": "0",                     # en tu PC es http, no https
    "COLA_SINCRONA": "1",                           # los avisos aparecen al instante
    "URL_PUBLICA": f"http://127.0.0.1:{PUERTO}",    # los links a la carta virtual abren en tu PC
    "TAREAS_AUTOMATICAS": "0",                      # sin respaldos de la base de demostración
    "WHATSAPP_TOKEN": "",                           # nunca manda mensajes reales
    "VERIFY_TOKEN": "demo", "META_APP_SECRET": "demo",
    # Llaves de Wompi de MENTIRA para el negocio "demo" (prefijo DEMO): sirven para firmar el pago simulado
    "DEMO_WOMPI_PUBLIC": "pub_test_DEMO",
    "DEMO_WOMPI_INTEGRITY": "demo_integrity_secret",
    "DEMO_WOMPI_EVENTS": "demo_events_secret",
})

if "--bambinos" in sys.argv:
    os.environ["DEMO_RESTAURANTE"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "restaurantes",
                                                  "bambinos.json")
    os.environ["DEMO_DIRECCION_LOCAL"] = "Carrera 32 # 14C-05, Cali"

from app import app  # noqa: E402  (tiene que ir después de fijar las variables)
from bot import demo  # noqa: E402

if __name__ == "__main__":
    demo.reiniciar()
    url = f"http://127.0.0.1:{PUERTO}/demo"
    print(f"\nDemostración lista en {url}  (Ctrl+C para cerrarla)\n")
    if ABRIR_NAVEGADOR:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    app.run(host="127.0.0.1", port=PUERTO, threaded=True)
