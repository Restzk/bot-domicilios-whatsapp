# Pruebas de ataque

Scripts que atacan el bot **en la demo local** para comprobar que sus protecciones funcionan. Los escribió
Geronimo practicando ciberseguridad: cada uno intenta una vulnerabilidad que el bot ya tiene resuelta.

No son parte de las pruebas automáticas (`tests/`): necesitan la demo encendida.

```bash
.\.venv\Scripts\python demo.py
```

Después, en otra terminal, desde la carpeta del proyecto:

```bash
.\.venv\Scripts\python pruebas_de_ataque\antispam.py
```

| Script | Qué intenta | Resultado esperado |
|---|---|---|
| `antispam.py` | Mandar 20 mensajes seguidos para saturar el bot | El bot ignora desde el mensaje 9 (más de 8 en 10 segundos) |
| `bloqueo_del_panel.py` | Adivinar la clave del panel probando muchas veces | Después de 5 claves malas, el intento 6 recibe 429 y queda bloqueado 15 minutos |
| `pago_falso.py` | Hacerse pasar por Wompi con un pago aprobado inventado | 401: la firma no es de Wompi y el pedido sigue sin pagar |
| `enlaces_en_el_nombre.py` | Meter enlaces de phishing en el nombre del cliente | Bloquea todas las trampas; "Carlos" y "Pedro" pasan |
| `datos_raros.py` | Mandar datos que no son texto (número, lista, `None`...) y una inyección SQL en el nombre | Los datos raros reciben 400; texto gigante y vacío dan 200; la inyección SQL queda guardada como un nombre más |

Dos de estos scripts encontraron fallas reales, que ya están corregidas:
- `enlaces_en_el_nombre.py`: `nequi.com.shop.mx` se colaba. Commit "Filtro de enlaces: bloquea dominios
  disfrazados y de otros paises", con pruebas en `tests/test_seguridad.py`.
- `datos_raros.py`: un número o una lista en vez de texto rompía la demo (error 500, porque `.strip()` solo
  existe para textos). Ahora la demo responde 400. Pruebas en `tests/test_demo.py`. Solo afectaba a la demo: los
  mensajes reales de WhatsApp siempre llegan como texto y firmados por Meta.

Úsalos solo contra tu propia demo. Probar ataques contra sistemas ajenos sin permiso es delito.
