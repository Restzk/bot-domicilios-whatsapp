import requests
# VULERABILIDAD DE ANTI SPAM
URL_POST = "http://127.0.0.1:5000/demo/cliente"
MENSAJES_A_ENVIAR = 20
for numero in range(1, MENSAJES_A_ENVIAR + 1):
    datos = {'texto': 'hola'}
    respuesta = requests.post(URL_POST, json=datos, timeout=5)
    print(f"Mensaje {numero}: el servidor respondió {respuesta.status_code}")
    pagina = requests.get("http://127.0.0.1:5000/demo/mensajes", timeout=5)
    ultimo = pagina.json()[-1]
    if 'anti-spam' in ultimo['texto']:
        print(f'Mensaje {numero} bloqueado por anti-spam')
        break
    print(ultimo)
else:
    print("No se ha bloqueado el servidor después de los mensajes.")

# Protección anti-spam: FUNCIONA