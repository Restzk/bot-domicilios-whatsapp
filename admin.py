"""
ADMIN: tareas del dueño del bot (tú), desde la terminal.
  python admin.py negocios                         lista los restaurantes
  python admin.py nuevo pizzeria-sol "Pizzería El Sol"
                                                   crea un restaurante con datos de ejemplo
  python admin.py clave pizzeria-sol               crea o cambia la clave del panel web de ese restaurante
  python admin.py pin pizzeria-sol                 crea o cambia el PIN de los comandos del dueño por WhatsApp
  python admin.py telefono pizzeria-sol 1234567890 conecta su número de WhatsApp (el "phone_id" que da Meta)
  python admin.py exportar pizzeria-sol            imprime su configuración (JSON) para revisarla o editarla
  python admin.py importar pizzeria-sol datos.json reemplaza su configuración por la de un archivo JSON
  python admin.py fudo pizzeria-sol                prueba las llaves de Fudo y llena los códigos de Fudo del menú
                                                   (empareja por nombre exacto; los que no, te los muestra)
Después de crear un restaurante: pon sus llaves de Wompi en las variables de entorno
<PREFIJO>_WOMPI_PUBLIC / _INTEGRITY / _EVENTS y entra al panel para cambiar menú, zonas y horario.
Para Fudo: <PREFIJO>_FUDO_KEY y <PREFIJO>_FUDO_SECRET (Fudo > Administración > Usuarios, Plan Pro).
"""
import copy
import getpass
import re
import sys

from werkzeug.security import generate_password_hash

from bot import config, db, negocios

MIN_CLAVE = 10


def listar():
    for nid, n in config.NEGOCIOS.items():
        acceso = "con panel" if db.clave_panel(nid) else "sin clave de panel"
        print(f"{nid:25} {n['nombre']:30} prefijo={n.get('prefijo_env')}  ({acceso})")


def nuevo(negocio_id, nombre):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,40}", negocio_id):
        sys.exit("El id debe ser corto, en minúsculas, con números o guiones (ej: pizzeria-sol).")
    if negocio_id in config.NEGOCIOS:
        sys.exit(f"Ya existe un negocio con id {negocio_id}.")
    datos = negocios.plantilla(nombre, negocio_id)
    negocios.guardar(negocio_id, datos)
    print(f"Creado {negocio_id}. Variables de entorno de Wompi: {datos['prefijo_env']}_WOMPI_PUBLIC, "
          f"{datos['prefijo_env']}_WOMPI_INTEGRITY, {datos['prefijo_env']}_WOMPI_EVENTS")
    print(f"URL de eventos para Wompi: https://TU-DOMINIO/webhook-pagos/{negocio_id}")
    print(f"Siguientes pasos: python admin.py clave {negocio_id}   y   python admin.py pin {negocio_id}")


def clave(negocio_id):
    if negocio_id not in config.NEGOCIOS:
        sys.exit(f"No existe el negocio {negocio_id}.")
    primera = getpass.getpass(f"Clave nueva para el panel de {negocio_id} (mínimo {MIN_CLAVE} caracteres): ")
    if len(primera) < MIN_CLAVE:
        sys.exit("Muy corta.")
    if getpass.getpass("Repítela: ") != primera:
        sys.exit("No coinciden.")
    db.guardar_clave_panel(negocio_id, generate_password_hash(primera))
    print("Listo. Entrega la clave al restaurante por un canal privado.")


def pin(negocio_id):
    if negocio_id not in config.NEGOCIOS:
        sys.exit(f"No existe el negocio {negocio_id}.")
    primero = getpass.getpass(f"PIN nuevo para los comandos del dueño de {negocio_id} (6 a 8 números): ")
    if not re.fullmatch(r"[0-9]{6,8}", primero) or len(set(primero)) < 3:
        sys.exit("Deben ser de 6 a 8 números y no tan repetidos (nada de 111111).")
    if getpass.getpass("Repítelo: ") != primero:
        sys.exit("No coinciden.")
    db.guardar_pin_dueno(negocio_id, generate_password_hash(primero))
    print("Listo. Entrégale el PIN al dueño por un canal privado. Lo usa escribiéndole al bot: pin <su PIN>")


def _dueno_del_numero(phone_id, excepto):
    """El otro negocio que ya usa este phone_id, o None. Dos negocios con el mismo número harían que los
    mensajes de los clientes de uno le lleguen al otro."""
    return next((nid for nid, n in config.NEGOCIOS.items() if nid != excepto and phone_id and n["phone_id"] == phone_id),
                None)


def telefono(negocio_id, phone_id):
    if negocio_id not in config.NEGOCIOS:
        sys.exit(f"No existe el negocio {negocio_id}.")
    if not re.fullmatch(r"[0-9]{6,30}", phone_id):
        sys.exit("El phone_id son solo números (cópialo de Meta: WhatsApp → Configuración de la API).")
    otro = _dueno_del_numero(phone_id, negocio_id)
    if otro:
        sys.exit(f"Ese número ya está conectado al negocio {otro}. No se cambió nada.")
    datos = copy.deepcopy(config.NEGOCIOS[negocio_id])
    datos["phone_id"] = phone_id
    negocios.guardar(negocio_id, datos)
    print(f"Listo: {negocio_id} recibe los mensajes del phone_id {phone_id}.")


def exportar(negocio_id):
    if negocio_id not in config.NEGOCIOS:
        sys.exit(f"No existe el negocio {negocio_id}.")
    print(negocios.a_json(config.NEGOCIOS[negocio_id]))


def importar(negocio_id, ruta):
    with open(ruta, encoding="utf-8") as f:
        try:
            datos = negocios.desde_json(f.read())  # valida que sea JSON y el menú, y ajusta las llaves numéricas
        except ValueError as e:
            sys.exit(f"El archivo no es válido: {e}. No se cambió nada.")
    for campo in ("nombre", "menu", "zonas", "horario", "pagos"):
        if campo not in datos:
            sys.exit(f"Al archivo le falta el campo '{campo}'.")
    otro = _dueno_del_numero(datos.get("phone_id"), negocio_id)
    if otro:
        sys.exit(f"El phone_id del archivo ya está conectado al negocio {otro}. No se cambió nada.")
    negocios.guardar(negocio_id, datos)
    print(f"Configuración de {negocio_id} actualizada.")


def _normalizar_nombre(texto):
    return " ".join(str(texto or "").lower().split())


def conectar_fudo(negocio_id):
    """Comprueba las llaves (pide un token y lista los productos de Fudo) y llena el código de Fudo de cada
    producto del menú cuyo nombre coincide exacto. NO crea ninguna venta: es seguro correrlo cuando quieras."""
    from bot import fudo
    if negocio_id not in config.NEGOCIOS:
        sys.exit(f"No existe el negocio {negocio_id}.")
    negocio = config.NEGOCIOS[negocio_id]
    if not fudo.llaves_puestas(negocio):
        prefijo = negocio.get("prefijo_env")
        sys.exit(f"Faltan las variables de entorno {prefijo}_FUDO_KEY y {prefijo}_FUDO_SECRET.")
    try:
        productos = fudo.productos(negocio_id, negocio)
    except fudo.ErrorFudo as e:
        sys.exit(f"Fudo respondió con un error: {e}")
    print(f"✅ Llaves correctas. Fudo tiene {len(productos)} productos.")
    por_nombre = {}
    for pid, nombre, _precio in productos:
        por_nombre.setdefault(_normalizar_nombre(nombre), []).append(pid)
    datos = copy.deepcopy(negocio)
    sin_codigo = []
    for num, item in datos["menu"].items():
        if item.get("fudo_id"):
            continue
        candidatos = por_nombre.get(_normalizar_nombre(item["nombre"]), [])
        if len(candidatos) == 1:  # solo si hay UNO con ese nombre: con dos iguales, mejor que lo elija una persona
            item["fudo_id"] = str(candidatos[0])
            print(f"  {num}. {item['nombre']} -> código Fudo {candidatos[0]}")
        else:
            sin_codigo.append(item["nombre"])
    negocios.guardar(negocio_id, datos)
    if sin_codigo:
        print("\nEstos productos no tienen código de Fudo (ponlo a mano en el panel > Menú):")
        for nombre in sin_codigo:
            print(f"  - {nombre}")
        print("\nProductos en Fudo (código, nombre, precio):")
        for pid, nombre, precio in productos[:300]:
            print(f"  {pid:>8}  {nombre}  {precio}")
    else:
        print("\n✅ Todos los productos del menú tienen su código de Fudo.")


if __name__ == "__main__":
    comandos = {"negocios": (listar, 0), "nuevo": (nuevo, 2), "clave": (clave, 1), "pin": (pin, 1),
                "telefono": (telefono, 2), "fudo": (conectar_fudo, 1),
                "exportar": (exportar, 1), "importar": (importar, 2)}
    if len(sys.argv) < 2 or sys.argv[1] not in comandos or len(sys.argv) - 2 != comandos[sys.argv[1]][1]:
        sys.exit(__doc__)
    funcion, _ = comandos[sys.argv[1]]
    funcion(*sys.argv[2:])
