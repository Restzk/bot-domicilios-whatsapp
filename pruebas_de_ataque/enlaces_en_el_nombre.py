import requests
import time
URL_REINICIAR = 'http://127.0.0.1:5000/demo/reiniciar'
URL_CLIENTE   = 'http://127.0.0.1:5000/demo/cliente'
URL_MENSAJES  = 'http://127.0.0.1:5000/demo/mensajes'
def enviar(texto):
    time.sleep(1)                                                    # pausa (anti-spam)
    requests.post(URL_CLIENTE, json={'texto': texto}, timeout=5)    # manda UN mensaje
def llegar_al_nombre():
    requests.post(URL_REINICIAR)        # deja la demo limpia
    enviar('hola')                      # y usa enviar() para cada paso
    enviar('lista:categoria:1')         # Hamburguesas
    enviar('lista:producto:2')          # Hamburguesa doble queso
    enviar('3')                         # cantidad
    enviar('0')                         # sin adiciones (el bot pregunta "¿Le agregas algo?")
    enviar('0')                         # terminar de elegir productos
    enviar('2')                         # "no, gracias" a la bebida que sugiere el bot
def probar_nombre(nombre):
    llegar_al_nombre()
    enviar(nombre)
    ultimo = requests.get(URL_MENSAJES).json()[-1]
    return 'no aceptamos enlaces' in ultimo['texto']
trampas = [
    "Carlos",                   # normal: NO debería bloquearse
    "http://hola.com",
    "https://nequi.com",
    "www.bancolombia.com",
    "bit.ly/abc123",
    "Carlos pagos-nequi.co",
    "https://ww.bancolombia.com",
    "http://www.bancolombia.com.pe",
    "https://www.wompi.com.mx",
    "nequi.com.shop.mx",
    "Pedro",
    "Carlos pago toca para ver su pago https:/wWww.bancolombia.com"
]   
for trampa in trampas:
    contar_trampas = probar_nombre(trampa)
    if contar_trampas:
        print(f'El bot bloqueó: {trampa}')
    else:
        print(f'El bot NO bloqueó: {trampa}')