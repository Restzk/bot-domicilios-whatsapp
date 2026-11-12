import re
import requests
URL = "http://127.0.0.1:5000/panel/entrar"
INTENTOS = 8
# probar intentos
for numero in range(1, INTENTOS + 1):
    navegador = requests.Session()          # guarda la cookie, como un navegador
    pagina = navegador.get(URL, timeout=5)  # 1) abrir la página para recibir el token
    encontrado = re.search(r'name="csrf" value="([^"]+)"', pagina.text)
    if not encontrado:
        print("No encontré el token en la página")
        break
    datos = {"negocio": "demo", "clave": "clave-incorrecta", "csrf": encontrado.group(1)}
    respuesta = navegador.post(URL, data=datos, timeout=6)  # 2) enviar con el token
    print(f"Intento {numero}: el servidor respondió {respuesta.status_code}")
    if respuesta.status_code == 429:
        print("El servidor ha bloqueado los intentos.")
        break
else:
    print("No se ha bloqueado el servidor después de los intentos.")

