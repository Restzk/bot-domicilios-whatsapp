# Bot de domicilios por WhatsApp

Bot que toma pedidos de restaurantes por WhatsApp de principio a fin: menú, carrito, zonas con costo
de domicilio y pedido mínimo, horario de atención, y tres formas de pago (efectivo con cálculo de cambio,
transferencia con comprobante, y link de pago de **Wompi** confirmado automáticamente para evitar pagos falsos).
Un mismo servidor atiende a varios restaurantes, cada uno con su propio número de WhatsApp.

## Qué hace

- 🛒 Conversación guiada: menú → cantidades → nombre → zona → dirección → pago → confirmación.
- 📝 Notas para la cocina ("sin cebolla") antes de confirmar.
- 📍 Acepta la ubicación que manda el cliente con el clip de WhatsApp; el dueño la recibe como link de Google Maps.
- 🚫 Productos agotados: el dueño los quita y los vuelve a poner desde WhatsApp, sin tocar código.
- 🕐 Respeta el horario de cada negocio (también horarios que pasan de medianoche).
- 💳 **Link de pago Wompi** con firma de integridad y vencimiento: el valor no se puede alterar y el pedido
  solo se despacha cuando Wompi confirma el pago por webhook firmado. Si el monto no coincide, queda en revisión.
- 🧾 Transferencias: el cliente manda la captura, el bot se la reenvía al dueño, y el dueño confirma
  con `pagado 12` solo después de verla en su banco (una captura sola nunca confirma un pago).
- 🔧 **Panel del dueño por WhatsApp**:

  | Comando | Qué hace |
  |---|---|
  | `pedidos` | lo que hay por atender |
  | `pagado 12` / `rechazar 12` | confirmar o rechazar el pago del pedido 12 (se avisa al cliente) |
  | `salio 12` | avisar al cliente que su pedido va en camino |
  | `cancelar 12` | cancelar el pedido y avisar al cliente (si ya pagó, recuerda devolver el dinero) |
  | `agotado 3` / `disponible 3` | quitar o volver a poner el producto 3 del menú |
  | `menu` | ver el menú como lo ven los clientes |
  | `resumen` | ventas de hoy, lo más vendido y pagos pendientes (`resumen semana`, `resumen mes`) |
  | `pausa` / `reanudar` | dejar de tomar pedidos nuevos / volver a tomarlos |
  | `ayuda` | la lista de comandos |
- 🛵 Aviso inmediato al dueño de cada pedido nuevo, pago confirmado o alerta (con plantilla de Meta como
  respaldo para que el aviso llegue aunque el dueño no haya escrito en 24 horas).

## Seguridad

- Cada aviso de Meta se verifica con su firma HMAC (`X-Hub-Signature-256`) y cada aviso de Wompi con su checksum.
- Mensajes reenviados por Meta no se procesan dos veces; más de 20 mensajes por minuto desde un número se ignoran.
- Los comandos del dueño solo se aceptan desde su número, y solo sobre pedidos de su propio negocio.
- Límites de tamaño en todos los textos del cliente; consultas SQL siempre parametrizadas.
- Llaves solo en variables de entorno / archivo `.env` (que no se sube al repositorio). La base de datos con datos
  de clientes (`*.db`) tampoco se sube.

## Estructura

```
app.py                 servidor Flask (puertas de entrada de Meta y Wompi)
simulador.py           conversar con el bot desde la terminal
bot/
  config.py            negocios: menú, horario, zonas, pagos
  calculos.py          dinero y carrito
  horario.py           ¿está abierto? mensaje de cerrado
  db.py                base de datos: pedidos, sesiones, mensajes, pausas, agotados
  pagos.py             métodos de pago, link de Wompi, webhook
  textos.py            todos los mensajes al cliente
  notificaciones.py    avisos al dueño (consola + WhatsApp)
  dueno.py             comandos del dueño por WhatsApp
  whatsapp.py          enviar mensajes e imágenes por la API de Meta
  flujo.py             la conversación (máquina de estados)
tests/                 pruebas automáticas (tests/__init__.py pone llaves de prueba y una base temporal)
```

## Comandos

```
pip install -r requirements.txt
python simulador.py                              probar la conversación (con "!" hablas como el dueño: !pedidos;
                                                 con "@4.6097,-74.0817" mandas una ubicación;
                                                 con "$pagar" haces de Wompi, ver abajo)
python simulador.py --hora "2026-10-23 19:00"    probar con otra hora
python -m unittest discover -s tests -t .        correr las pruebas
python app.py                                    servidor local (puerto 5000)
gunicorn app:app                                 servidor de producción (Linux)
```

## Probar Wompi en el simulador

Si no hay llaves de Wompi en el `.env`, el simulador usa unas de demostración (solo en memoria) para que
aparezca "Link de pago". El link que genera no abre un pago real; en su lugar **tú haces de Wompi** con
estos comandos, que actúan sobre el último pedido con link:

| Comando | Qué simula | Qué hace el bot |
|---|---|---|
| `$pagar` | el cliente pagó el valor exacto | aprueba el pedido, avisa a cocina y al cliente |
| `$rechazar` | la tarjeta fue rechazada | marca RECHAZADO y le dice al cliente que intente de nuevo |
| `$monto 1000` | se pagó otro valor ($1.000) | deja el pedido en REVISAR y alerta al dueño |
| `$falso` | un impostor finge ser Wompi | firma inválida: responde 401 y no cambia nada |

Repite `$pagar` para ver que un aviso duplicado no avisa dos veces a cocina.

## Variables de entorno

Copia `.env.example` como `.env` y llénalo (en el hosting se ponen como variables de entorno).

| Variable | Para qué |
|---|---|
| `DB_PATH` | archivo de la base de datos (por defecto `pedidos.db`) |
| `WHATSAPP_TOKEN` | token de acceso de Meta (usa un token de *usuario del sistema*, no el temporal de 24 h) |
| `VERIFY_TOKEN` | texto largo y aleatorio que tú eliges para verificar el webhook de Meta (obligatorio) |
| `META_APP_SECRET` | "Clave secreta de la app" en developers.facebook.com → Configuración básica. Con ella se comprueba que cada mensaje viene de Meta (obligatorio: sin ella el webhook rechaza todo) |
| `GRAPH_VERSION` | versión de la API de Meta (por defecto `v23.0`) |
| `DONMARIO_PHONE_ID` | id del número de WhatsApp del negocio |
| `DONMARIO_DUENO_TEL` | WhatsApp del dueño con indicativo, p. ej. `573001234567` (recibe avisos y puede usar los comandos) |
| `DONMARIO_WOMPI_PUBLIC` / `_INTEGRITY` / `_EVENTS` | llaves de Wompi del negocio |
| `DONMARIO_PLANTILLA_AVISO` | nombre de la plantilla aprobada para avisos al dueño (ver abajo) |

URL de eventos en el panel de Wompi: `https://TU-DOMINIO/webhook-pagos/don-mario`

## Plantilla de aviso al dueño (regla de 24 horas)

Meta solo deja mandar mensajes normales a quien le escribió al bot en las últimas 24 horas. Si el dueño
no ha escrito, el aviso de "nuevo pedido" no llegaría. Para que nunca se pierda, el bot usa una
**plantilla aprobada** como respaldo. Créala una vez por negocio en WhatsApp Manager → Plantillas:

- **Nombre:** `aviso_pedido` (y pon ese nombre en `DONMARIO_PLANTILLA_AVISO`)
- **Categoría:** Utilidad · **Idioma:** Español (`es`)
- **Cuerpo:**
  ```
  Tienes un aviso en tu bot de pedidos: {{1}}. Escribe *pedidos* para ver el detalle.
  ```
- **Ejemplo para {{1}}:** `Nuevo pedido #12 de Ana por $59.000 (Efectivo)`

Cada plantilla enviada tiene un costo pequeño que cobra Meta; solo se usa cuando el mensaje normal falla.
Igual conviene que el dueño escriba `pedidos` al abrir cada día: así los avisos van como mensajes
normales (gratis) y con el detalle completo.

Antes de producción, haz un pago de prueba en el **sandbox de Wompi** (llaves `pub_test_` / `test_`):
el link lleva `expiration-time` y la firma de integridad lo incluye.

## Pendiente

- Panel web para el restaurante (hoy el panel es por WhatsApp).
- Menús y llaves en base de datos en vez de `config.py`, para manejar muchos restaurantes sin tocar código.
- PostgreSQL y cola de mensajes para alto volumen.
- Política de tratamiento de datos (Ley 1581 de 2012, Colombia).
