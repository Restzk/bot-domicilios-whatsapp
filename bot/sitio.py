"""
SITIO: la página pública del restaurante (/) y su política de privacidad (/privacidad).
Meta pide un sitio web y una política de privacidad para aprobar el negocio y poner la App en modo Activo;
así el mismo dominio del bot sirve para todo.

Los datos salen de sitio.json (o del archivo que diga SITIO_ARCHIVO). Si el archivo no existe,
las dos páginas responden 404, como antes: el servidor sigue sirviendo solo los webhooks y el panel.
"""
import json
import logging
import os

from flask import Blueprint, abort, render_template

log = logging.getLogger("domicilios")
CAMPOS = ("nombre", "documento", "direccion", "ciudad", "whatsapp", "correo", "horario")


def cargar(ruta=None):
    """Lee los datos del sitio. Devuelve None si no hay archivo o le falta algo (y lo deja en el log)."""
    ruta = ruta or os.environ.get("SITIO_ARCHIVO", "sitio.json")
    try:
        with open(ruta, encoding="utf-8") as f:
            datos = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        log.error("No se pudo leer %s: %s. La página del restaurante queda apagada.", ruta, e)
        return None
    faltan = [c for c in CAMPOS if not datos.get(c)]
    if faltan:
        log.error("A %s le faltan %s. La página del restaurante queda apagada.", ruta, ", ".join(faltan))
        return None
    return datos


def registrar(app):
    datos = cargar()
    bp = Blueprint("sitio", __name__, template_folder="plantillas")  # uno nuevo por app (las pruebas crean varias)

    def pagina(plantilla):
        if not datos:
            abort(404)
        return render_template(plantilla, s=datos)

    @bp.get("/")
    def inicio():
        return pagina("sitio/inicio.html")

    @bp.get("/privacidad")
    def privacidad():
        return pagina("sitio/privacidad.html")

    @bp.after_request
    def cabeceras(respuesta):
        respuesta.headers["X-Frame-Options"] = "DENY"
        respuesta.headers["X-Content-Type-Options"] = "nosniff"
        # Todo va dentro de la página: ni scripts ni nada de otros sitios
        respuesta.headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; img-src data:"
        return respuesta

    app.register_blueprint(bp)
