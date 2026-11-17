import requests
import time
URL_REINICIAR = "http://127.0.0.1:5000/demo/reiniciar"
URL_CLIENTE = "http://127.0.0.1:5000/demo/cliente"
URL_MENSAJES = "http://127.0.0.1:5000/demo/mensajes"
def enviar(texto):
    time.sleep(1)                                                    # pausa (anti-spam)
    return requests.post(URL_CLIENTE, json={'texto': texto}, timeout=5)    # manda UN mensaje
def reiniciar():
    requests.post(URL_REINICIAR)

def llegar_al_mensaje():
    mensajes = requests.get(URL_MENSAJES).json()   # la lista de todos los mensajes del chat
    if mensajes:                                  # si la lista tiene algo...
        return mensajes[-1]                       # ...devuelve el último
    return None                                   # si está vacía (pasa después de un 500), devuelve None

def llegar_al_nombre():    # deja la demo limpia
    reiniciar()
    enviar('hola')
    enviar('lista:categoria:2')
    enviar('lista:producto:6')
    enviar('2')
    enviar('0')
    enviar('0')
    enviar('2')
datos_raros = {
    "número": 123,
    "nada": None,
    "lista": ["hola"],
    "diccionario": {"x": 1},
    "booleano": True,
    "texto gigante": "a" * 5000,
    "texto vacío": "",
}
for nombre, valor in datos_raros.items():
    reiniciar()
    status_code = enviar(valor).status_code
    print(f"{nombre}: {llegar_al_mensaje()}, {status_code}")

llegar_al_nombre()
status_code = enviar("Robert'); DROP TABLE pedidos;--").status_code
print(f"{llegar_al_mensaje()['texto'][:80]} → {status_code}")