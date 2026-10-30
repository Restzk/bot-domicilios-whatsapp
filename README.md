# Bot de domicilios por WhatsApp

Bot que toma pedidos de restaurantes por WhatsApp de principio a fin: menú, carrito, zonas con costo
de domicilio y pedido mínimo, horario de atención, y tres formas de pago (efectivo con cálculo de cambio,
transferencia con comprobante, y link de pago de **Wompi** confirmado automáticamente para evitar pagos falsos).
Un mismo servidor atiende a varios restaurantes, cada uno con su propio número de WhatsApp.

## Qué hace

- 🛒 Conversación guiada: menú → cantidades → nombre → zona → dirección → pago → confirmación.
- 🕐 Respeta el horario de cada negocio (también horarios que pasan de medianoche).
- 💳 **Link de pago Wompi** con firma de integridad y vencimiento: el valor no se puede alterar y el pedido
  solo se despacha cuando Wompi confirma el pago por webhook firmado. Si el monto no coincide, queda en revisión.
- 🧾 Transferencias: el cliente manda la captura, el bot se la reenvía al dueño, y el dueño confirma
  con `pagado 12` solo después de verla en su banco (una captura sola nunca confirma un pago).
- 🔧 **Panel del dueño por WhatsApp**: `pedidos`, `pagado 12`, `rechazar 12`, `pausa`, `reanudar`, `ayuda`.
- 🛵 Aviso inmediato al dueño de cada pedido nuevo, pago confirmado o alerta.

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
  db.py                base de datos: pedidos, sesiones, mensajes, pausas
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
python simulador.py                              probar la conversación (con "!" hablas como el dueño: !pedidos)
python simulador.py --hora "2026-10-23 19:00"    probar con otra hora
python -m unittest discover -s tests -t .        correr las pruebas
python app.py                                    servidor local (puerto 5000)
gunicorn app:app                                 servidor de producción (Linux)
```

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

URL de eventos en el panel de Wompi: `https://TU-DOMINIO/webhook-pagos/don-mario`

**Regla de 24 horas de Meta:** el bot solo puede escribirle al dueño si el dueño le escribió en las últimas
24 horas. Que el dueño mande `pedidos` al abrir cada día y así recibe todos los avisos de la jornada.

Antes de producción, haz un pago de prueba en el **sandbox de Wompi** (llaves `pub_test_` / `test_`):
el link lleva `expiration-time` y la firma de integridad lo incluye.

## Pendiente

- Panel web para el restaurante (hoy el panel es por WhatsApp).
- Menús y llaves en base de datos en vez de `config.py`, para manejar muchos restaurantes sin tocar código.
- PostgreSQL y cola de mensajes para alto volumen.
- Política de tratamiento de datos (Ley 1581 de 2012, Colombia).
