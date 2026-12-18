# Bot de domicilios por WhatsApp

Bot que toma pedidos de restaurantes por WhatsApp de principio a fin: menú, carrito, zonas con costo
de domicilio y pedido mínimo, horario de atención, y tres formas de pago (efectivo con cálculo de cambio,
transferencia con comprobante, y link de pago de **Wompi** confirmado automáticamente para evitar pagos falsos).
Un mismo servidor atiende a varios restaurantes, cada uno con su propio número de WhatsApp.

## Qué hace

- 🛒 Conversación guiada: menú → cantidades → nombre → zona → dirección → pago → confirmación.
- 👆 **Menú para tocar**: el cliente abre una lista de WhatsApp y elige sin escribir números. Con más de 10 productos
  y al menos 2 categorías, elige primero la categoría; si una lista no cabe, aparece "Ver más". Si la lista no se
  puede enviar, llega el mismo menú como texto numerado, y escribir el número siempre funciona.
- 💸 **Plata por devolver**: si entra un pago de un pedido que no va a salir (cancelado, o con otro valor y rechazado),
  el panel lo avisa hasta que el dueño toque **Ya la devolví** (o escriba `devuelto 12`).
- 🕒 Cada restaurante pone en su panel el tiempo de entrega que se le promete al cliente.
- 👤 **Hablar con una persona**: si el cliente escribe *asesor*, *ayuda* o *reclamo*, el bot le da el teléfono del
  local y le avisa al restaurante en el panel y por WhatsApp, sin perder el pedido que iba haciendo.
- 📝 Notas para la cocina ("sin cebolla") antes de confirmar.
- 📍 Acepta la ubicación que manda el cliente con el clip de WhatsApp; el dueño la recibe como link de Google Maps.
- 🚫 Productos agotados: el dueño los quita y los vuelve a poner desde WhatsApp, sin tocar código.
- 🕐 Respeta el horario de cada negocio (también horarios que pasan de medianoche).
- 💳 **Link de pago Wompi** con firma de integridad y vencimiento: el valor no se puede alterar y el pedido
  solo se despacha cuando Wompi confirma el pago por webhook firmado. Si el monto no coincide, queda en revisión.
- 💳 **Pago al recibir sin comisión en línea** (panel > Negocio): además del efectivo, **tarjeta en el datáfono** que
  lleva el domiciliario o **QR / llave Bre-B**. El pedido se confirma de una vez; al dueño le llega "LLEVAR DATÁFONO"
  o "LLEVAR EL QR (entrega solo cuando el pago aparezca en la app del banco)". El bot nunca pide datos de tarjeta y
  rechaza un número de tarjeta escrito en el chat (prueba de Luhn), para que no quede guardado ni le llegue a nadie.
- 🧾 Transferencias: el cliente manda la captura, el bot se la reenvía al dueño, y el dueño confirma
  con `pagado 12` solo después de verla en su banco (una captura sola nunca confirma un pago).
- 🔧 **Panel del dueño por WhatsApp**:

  | Comando | Qué hace |
  |---|---|
  | `pedidos` | lo que hay por atender |
  | `pagado 12` / `rechazar 12` | confirmar o rechazar el pago del pedido 12 (se avisa al cliente) |
  | `salio 12` | avisar al cliente que su pedido va en camino |
  | `entregado 12` | el cliente lo recibió: suma un sello y le pide calificar de 1 a 5 |
  | `cancelar 12` | cancelar el pedido y avisar al cliente (si ya pagó, recuerda devolver el dinero) |
  | `agotado 3` / `disponible 3` | quitar o volver a poner el producto 3 del menú |
  | `menu` | ver el menú como lo ven los clientes |
  | `resumen` | ventas de hoy, lo más vendido y pagos pendientes (`resumen semana`, `resumen mes`) |
  | `reporte` | el reporte de la semana, el mismo que llega solo cada lunes a las 8 a. m. |
  | `zonas` | qué zonas reciben domicilios ahora y por qué no las que no |
  | `cerrar zona 3` / `abrir zona 3` | dejar de enviar a la zona 3 / volver a enviar (`cerrar zona 3 hasta 22:00` se abre sola) |
  | `limite 4 km` / `quitar limite` | no enviar más lejos de 4 km del local (también `limite 4 km hasta 23:00`) |
  | `cerrar zona sucre` / `abrir zona sucre` | igual que con el número, pero por nombre de barrio (si hay varios parecidos, pregunta cuál) |
  | `zonas con horario` | los barrios que se cierran solos cada día y a qué hora |
  | `cerrar zonas con horario` / `abrir zonas con horario` | cerrarlos todos ya / volver a abrirlos |
  | `horario zona sucre hasta 21:30` / `quitar horario zona sucre` | cambiar o quitar la hora en que un barrio se cierra solo |
  | `pausa` / `reanudar` | dejar de tomar pedidos nuevos / volver a tomarlos |
  | `ayuda` | la lista de comandos |
- 🛵 Aviso inmediato al dueño de cada pedido nuevo, pago confirmado o alerta (con plantilla de Meta como
  respaldo para que el aviso llegue aunque el dueño no haya escrito en 24 horas).
- 🖥️ **Panel web** (`/panel`) para cada restaurante: pedidos con botones (pagado, salió, cancelar), resumen
  del día, pausa, y edición de menú, precios, agotados, zonas, horario y formas de pago, sin tocar código.
  Los pedidos aparecen solos en el computador del local, suenan hasta que alguien toca **Entendido** y se pueden
  imprimir; el WhatsApp del dueño sigue llegando como respaldo.
- 🏪 **Varios restaurantes sin tocar código**: la configuración vive en la base de datos y se crea con `admin.py`.
- 🔒 **Ley 1581 (habeas data)**: aviso de tratamiento de datos al inicio de cada conversación y comando
  `borrar mis datos`, que anonimiza los pedidos del cliente sin alterar las ventas del resumen.
- ⚡ Cola en segundo plano: el servidor le responde a Meta al instante y procesa los mensajes de cada
  cliente en orden.

### Barrios, sticker, asesor y tono

- 🔎 **Buscador de barrios**: con más de 10 zonas no se manda la lista entera. El cliente escribe el nombre o una parte
  (*san fer*), sin importar tildes ni mayúsculas, o toca **Ver barrios** para verlos por letra (A – B, C, …) en orden
  alfabético. Si escribe mal, el bot sugiere los parecidos. Cada barrio puede tener una **nota** para el cliente
  (ej: "algunas direcciones pagan $3.000") y una hora en que se cierra solo todos los días.
- 🧸 **Sticker de bienvenida** (panel > Negocio): un link https a un `.webp` de 512×512 (o el id que da Meta). Sale antes
  del saludo; si falla, el saludo llega igual.
- 👤 **Asesor** al inicio (opción 3 de "¿domicilio o recoger?") y al final (en el mensaje de confirmación).
- 💬 **Tono cercano**: los mensajes hablan como alguien del restaurante, sin decir que es una persona.

### Domicilio por distancia y cierre de zonas

- 🛰️ **Por distancia** (panel > Negocio): con la ubicación del local y una tabla de precios por km (ej: hasta 2 km
  $3.000, hasta 4 km $5.000, hasta 6 km $7.000), el bot le pide al cliente su **ubicación de WhatsApp** y cobra
  según la distancia: línea recta (fórmula del haversine) × 1,3 para parecerse al recorrido por las calles. Sin
  Google Maps: no cuesta nada ni necesita otra llave. Quien no manda ubicación elige su barrio como siempre. Más
  lejos que la última fila: "no llegamos" (y se le ofrece recoger). Cada fila puede tener su pedido mínimo y su
  horario (ej: más de 4 km solo hasta las 21:00).
- 🚫 **Cierre de zonas**: con comandos (`cerrar zona 3`, `limite 4 km`...), con los botones *Cerrar*, *Cerrar 1 hora*
  y *Abrir* de la pantalla de pedidos, o **programado** con el horario de entrega de cada zona en el panel. El
  cliente ve la zona tachada y el porqué. Se revisa al elegir la zona y otra vez al confirmar (y, si el pedido es
  programado, a la hora para la que es).
- 🔒 El precio siempre lo calcula el servidor con la tabla del dueño. Una ubicación se puede elegir en cualquier
  punto del mapa, así que al dueño le llega la distancia y el mapa de cada pedido, y un **⚠️ OJO** si eligió un
  barrio más barato de lo que costaría por su ubicación. Si el total sube después de decir con cuánto paga en
  efectivo, se le vuelve a preguntar. "Borrar mis datos" también borra la ubicación y la distancia.

### Recoger en el local y conexión con Fudo

- 🏃 **Recoger en el local** (panel > Negocio): al saludar, el bot pregunta *¿domicilio o recoger?*. Quien recoge no
  paga domicilio ni tiene pedido mínimo, no se le pide dirección, y si paga en efectivo lo hace en el mostrador. El
  dueño avisa que está listo con el botón **✅ Listo para recoger** o escribiendo `listo 12`. Los sellos (domicilio
  gratis) no se gastan en un pedido para recoger.
- 🧾 **Fudo** (panel > Negocio y Menú): cada pedido **pagado** se crea solo como venta en Fudo, para que los meseros
  no lo digiten. Cómo es seguro y no pierde pedidos:
  - Antes de llamar a Fudo, el pedido queda en una **bandeja de salida** en la base (`fudo_envios`): si Fudo está
    caído o el servidor se reinicia, se reintenta solo (30 s, 1 min, 2 min... hasta 8 veces) y respeta el
    `Retry-After` cuando Fudo pide esperar.
  - **Nunca dos veces**: un envío por pedido (lo impone la base). Si la conexión se corta *después* de mandarlo, no
    se sabe si quedó creado, así que queda **❓ Revisa si está en Fudo** y NO se reintenta solo (duplicaría la
    venta): el dueño revisa y toca *Reenviar a Fudo* o *Ya está en Fudo*.
  - Si algo falla (un producto sin código de Fudo, llaves malas), el panel lo marca en rojo y al dueño le llega un
    WhatsApp. El pedido sigue en el panel y en su WhatsApp como siempre: **Fudo es un extra, nunca un punto de falla**.
  - Llaves: `<PREFIJO>_FUDO_KEY` y `<PREFIJO>_FUDO_SECRET` en el servidor (Fudo > Administración > Usuarios, Plan
    Pro). Nunca se guardan en la base ni se ven en el panel; solo viajan por HTTPS.
  - `python admin.py fudo <negocio>` prueba las llaves y llena los códigos de Fudo del menú por nombre (no crea ventas).
  - Pagos por link tardíos no se mandan solos (primero se confirma con el cliente): se mandan con **📤 Enviar a Fudo**.
    El efectivo se manda al confirmarse solo si el dueño lo activa.
  - ⚠️ **Por confirmar con Fudo antes del primer restaurante:** la documentación pública de Fudo
    (`https://api.fu.do/v1alpha1/openapi.yml`) explica cómo agregar productos a una venta, pero no cómo abrir una
    nueva. Se usa la extensión *atomic operations* de JSON:API que la propia documentación menciona, con la ruta
    configurable en `FUDO_RUTA_OPERACIONES` (por defecto `/operations`). Hay que confirmarlo con soporte@fu.do.

### Para vender más y que el cliente vuelva

| Función | Cómo se usa | Protección |
|---|---|---|
| 🔁 **Repetir** ("lo de siempre") | al saludar, el cliente escribe `repetir` | el total se calcula con los precios de HOY; lo agotado se quita |
| ➕ **Adiciones** | el dueño las escribe en el panel (Menú): `Tocineta 3000, Sin cebolla` | solo números de la lista; sin enlaces; máximo 8 |
| 💡 **Sugerencia** | el dueño elige hasta 3 productos en orden (panel > Menú); el bot ofrece el primero cuya categoría el cliente no lleva (hamburguesa + papas + bebida → postre; solo postre → bebida) | se ofrece uno solo, una vez, y nunca algo agotado |
| 📦 **Seguimiento** | el cliente escribe `estado` | cada quien ve solo su propio pedido |
| ⭐ **Calificaciones** | tras `entregado 12`, el cliente responde de 1 a 5 | una por pedido y solo del cliente de ese pedido; 1-3 llegan en privado al dueño, 4-5 reciben el link de Google |
| 🎁 **Sellos** | el dueño pone la meta en el panel (Clientes) | solo cuentan entregados, uno por pedido; se gastan y devuelven en la misma transacción |
| 🎟️ **Cupones** | el dueño los crea en el panel (Clientes); el cliente escribe `cupon AMIGO10` | 1 vez por cliente (aunque borre sus datos), límite de usos atómico, 5 intentos fallidos cada 15 min, máximo 50 %; si un pago rechazado se reintenta y se aprueba, el cupón se vuelve a gastar |
| ⏰ **Programados** | el cliente escribe `programar 7:30 pm` (también con el local cerrado) | mínimo 30 min y máximo 2 días, dentro del horario; recordatorio al dueño 40 min antes |
| 📈 **Reporte semanal** | llega solo los lunes; `reporte` lo muestra cuando quieras | solo totales, nunca nombres ni teléfonos |

## Seguridad

- Cada aviso de Meta se verifica con su firma HMAC (`X-Hub-Signature-256`) y cada aviso de Wompi con su checksum.
- Mensajes reenviados por Meta no se procesan dos veces; anti-spam: se ignoran los mensajes de un número que manda más de 8 en 10 segundos o más de 20 por minuto (también en la demostración; el dueño no tiene límite).
- Los comandos del dueño solo se aceptan desde su número, y solo sobre pedidos de su propio negocio. Como el
  número no prueba que sea el dueño (celular perdido o WhatsApp robado), además piden un **PIN** (`pin 123456`)
  que los abre por 12 horas, con bloqueo tras 5 intentos fallidos. Lo crea `python admin.py pin <negocio>`.
- Se ignoran los avisos de Meta con más de 2 días (un aviso capturado y reenviado no se procesa).
- Límites de tamaño en todos los textos del cliente; consultas SQL siempre parametrizadas.
- No se aceptan enlaces en el nombre, la dirección ni las notas del cliente: le llegan al dueño desde el número
  del bot y servirían para hacer phishing.
- `VERIFY_TOKEN` y `PANEL_SECRET_KEY` deben tener al menos 32 caracteres aleatorios: si son cortas o se quedaron
  con el texto de ejemplo, el webhook no se verifica y el panel no arranca (una `PANEL_SECRET_KEY` débil permitiría
  fabricar la cookie y entrar al panel sin clave). La sesión del panel dura como máximo 16 horas.
- Los avisos con datos de clientes no se escriben en los logs del hosting.
- GitHub revisa las librerías en cada subida (`pip-audit`) y Dependabot propone cada semana las versiones nuevas.
- Llaves solo en variables de entorno / archivo `.env` (que no se sube al repositorio). La base de datos con datos
  de clientes (`*.db`) tampoco se sube. Las llaves de Wompi nunca se guardan en la base.
- Panel web: claves guardadas como hash, bloqueo tras 5 intentos fallidos, cookie firmada solo por HTTPS,
  token anti-CSRF en cada formulario, cabeceras contra clickjacking, y cada restaurante solo ve lo suyo.
  El `phone_id` de WhatsApp no se puede cambiar desde el panel (evita que un restaurante se quede con los
  mensajes de otro).

## Estructura

```
app.py                 servidor Flask (puertas de entrada de Meta y Wompi, y el panel web)
admin.py               crear restaurantes, claves del panel, número de WhatsApp, exportar/importar
respaldo.py            copia de seguridad extra, a mano (la diaria es automática)
demo.py                demostración en el navegador para mostrar a restaurantes
simulador.py           conversar con el bot desde la terminal
Procfile               comando de arranque para el hosting
bot/
  config.py            ajustes generales y el negocio de EJEMPLO (se copia a la base la primera vez)
  negocios.py          carga los negocios desde la base y los mantiene al día
  calculos.py          dinero y carrito
  horario.py           ¿está abierto? mensaje de cerrado
  db.py                TODA la base de datos (único archivo con SQL)
  pagos.py             métodos de pago, link de Wompi, webhook
  textos.py            todos los mensajes al cliente
  notificaciones.py    avisos al dueño (consola + WhatsApp)
  dueno.py             comandos del dueño (los usan WhatsApp y el panel web)
  panel.py             panel web del restaurante
  plantillas/          páginas HTML del panel y de la demostración
  demo.py              la demostración (solo con python demo.py)
  antispam.py          límite de mensajes por número (ráfagas y por minuto)
  cola.py              trabajo en segundo plano
  tareas.py            respaldo diario y vencimiento de links, automáticos
  respaldos.py         la copia de seguridad de la base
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

## Pruebas automáticas y librerías

- Cada vez que se sube un cambio a GitHub, las pruebas corren solas (pestaña **Actions** del repositorio,
  archivo `.github/workflows/pruebas.yml`) en Python 3.12 y 3.14. Si algo se rompe, el commit queda con una ❌
  y GitHub te avisa por correo. **No publiques en el hosting una versión con ❌.**
- `requirements.txt` tiene versiones **exactas** (`==`): el hosting instala siempre lo mismo que se probó.
  Para actualizar una librería: cambia su versión, corre las pruebas, y solo si pasan sube el cambio.

## Mapa del código con graphify

Uso [graphify](https://github.com/Graphify-Labs/graphify) para ver el proyecto como un mapa interactivo: cada punto es
un archivo, una función o una clase, y las líneas muestran cómo se conectan. No es parte del bot ni se instala en el
servidor: es solo una herramienta para trabajar en mi computador.

Me sirve para:

- **Entender el código mientras aprendo Python**: ver qué partes son las más importantes y por dónde empezar a leer.
- **Cambiar algo con menos riesgo**: antes de tocar una función, ver qué otras partes dependen de ella.
- **Seguir un recorrido completo**: por ejemplo, desde que el cliente paga hasta que suena el aviso en el panel.
- **Preguntarle a la IA sobre el proyecto**: puede consultar el mapa sin tener que leer todos los archivos.

```bash
graphify update .                       # crea o actualiza el mapa (hay que correrlo después de cambiar el código)
graphify explain "handle_message"       # explica una función y con qué se conecta
graphify path "handle_message" "db"     # muestra cómo se conectan dos partes
```

El mapa queda en `graphify-out/graph.html`, que se abre con doble clic en el navegador. Esa carpeta no se sube a GitHub.
Con `graphify update` el código se analiza en el computador, sin usar inteligencia artificial, y no entran los archivos
de `.gitignore`, como `.env` y las bases de datos con datos de clientes.

## Publicar en un hosting (Render, Railway o un VPS)

El `Procfile` ya trae el comando de arranque: `gunicorn` con **1 proceso y 8 hilos**. Es lo adecuado para
SQLite y para la cola en memoria (con varios procesos, cada uno tendría su propia cola).

1. **Disco persistente**: crea un disco (Render: "Disk"; Railway: "Volume") montado, por ejemplo, en `/data`
   y pon `DB_PATH=/data/pedidos.db`. **Sin esto, el hosting borra la base en cada reinicio.**
2. **Variables de entorno**: todas las de la tabla de abajo. En el hosting pon además `PROXIES_CONFIABLES=1`
   (el hosting pone 1 proxy delante del bot; sin esto, el bloqueo de claves del panel vería a todos con la
   misma IP).
3. **HTTPS**: Render y Railway lo dan solos. En un VPS usa Caddy o Nginx + Let's Encrypt.
4. **Webhooks**: en Meta, `https://TU-DOMINIO/webhook`; en Wompi, `https://TU-DOMINIO/webhook-pagos/<negocio>`.
5. **Copias de seguridad: son automáticas.** El bot hace una copia de la base todos los días desde las 4 a. m.
   (hora de Colombia), por dentro, sin programar nada en el hosting. (En Render y Railway una tarea programada
   aparte no podría leer el disco del bot.) Pon `RESPALDOS_DIR=/data/respaldos` para que las copias queden en
   el disco persistente. Cada cierto tiempo descarga una copia a un lugar privado: si el disco del hosting se
   daña, se pierde junto con las copias. Para una copia extra a mano: `python respaldo.py`.
6. **Monitor**: crea una alerta gratuita en UptimeRobot que revise `https://TU-DOMINIO/salud` cada 5 minutos.
   `/salud` responde error si el bot está caído **o si la copia de seguridad lleva más de 2 días sin hacerse**,
   así te enteras de los dos problemas con una sola alerta.
7. **Restaurantes**: entra al servidor (Render: "Shell") y usa `python admin.py` (ver abajo).
8. **Llaves**: crea `VERIFY_TOKEN` y `PANEL_SECRET_KEY` con
   `python -c "import secrets; print(secrets.token_urlsafe(32))"` (una distinta para cada una). Para WhatsApp usa
   un token de **usuario del sistema** con solo los permisos `whatsapp_business_messaging` y
   `whatsapp_business_management`, nunca el de tu cuenta personal. Cámbialo (y las llaves de Wompi) cada pocos meses
   y de inmediato si crees que alguien lo vio: se reemplaza en las variables del hosting sin tocar código.

## Agregar un restaurante (sin tocar código)

```
python admin.py nuevo pizzeria-sol "Pizzería El Sol"     crea el negocio con datos de ejemplo
python admin.py clave pizzeria-sol                       crea la clave de su panel web
python admin.py pin pizzeria-sol                         crea el PIN de sus comandos por WhatsApp
python admin.py telefono pizzeria-sol 1234567890         conecta su número de WhatsApp (phone_id de Meta)
python admin.py exportar pizzeria-sol > sol.json         (opcional) revisar o editar toda su configuración
python admin.py importar pizzeria-sol sol.json           (opcional) aplicar un JSON editado
```

1. El `phone_id` (número de WhatsApp) solo se cambia con `admin.py telefono`, que rechaza un número que ya use
   otro restaurante. Por seguridad no se edita desde el panel.
2. En el hosting agrega sus llaves de Wompi con el prefijo que muestra `admin.py negocios`:
   `PIZZERIA_SOL_WOMPI_PUBLIC`, `PIZZERIA_SOL_WOMPI_INTEGRITY`, `PIZZERIA_SOL_WOMPI_EVENTS`.
3. En Wompi, URL de eventos: `https://TU-DOMINIO/webhook-pagos/pizzeria-sol`.
4. El restaurante entra a `https://TU-DOMINIO/panel` y ajusta menú, precios, zonas, horario y su WhatsApp.

## Demostración para vender (en el navegador, sin cuentas)

> ⚠️ **Esto es solo un simulador y una demostración, no el bot en funcionamiento.**
> No envía mensajes reales de WhatsApp, no se conecta a Meta ni a Wompi, y **no cobra dinero real**:
> el chat se muestra en una página web y el pago es una pantalla de mentira.
>
> **Por qué existe:** para poder mostrarles el bot a los dueños de restaurantes mientras se tramitan las cuentas
> de Meta (WhatsApp) y Wompi, que se necesitan para usarlo de verdad y pueden tardar días. Así el bot se puede
> enseñar y vender desde ya, en un portátil, sin depender de esas cuentas.

```
python demo.py
python demo.py --bambinos   # con la carta, los barrios y el nombre de Bambino's
```

Abre `http://127.0.0.1:5000/demo` con dos celulares con apariencia de WhatsApp: el del **cliente** (pide, manda
su ubicación y el comprobante, y paga en una página de pago de demostración) y el del **dueño** (recibe los
avisos y escribe comandos). El botón **Panel del restaurante** abre el panel web de verdad, sin clave.

- Por dentro usa el código real del bot: la misma conversación, los mismos cálculos, los mismos pagos con firma y el
  mismo panel. Lo único simulado es WhatsApp (los mensajes se ven en la página) y Wompi (la pantalla de pago).
- No necesita Meta, Wompi ni internet. Usa su propia base (`demo.db`) y empieza limpia cada vez.
- **Reiniciar demo** deja todo como nuevo antes de cada reunión.
- Solo responde desde tu propio computador y solo existe con `python demo.py` (nunca en el servidor real).
- Para cerrarla: `Ctrl+C` en la ventana donde la abriste.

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

## Carta virtual (pedir en una página, sin tocar opción por opción)

Con la carta prendida, el saludo es corto y trae tres botones: **Domicilio**, **Recoger** y **Hablar con alguien**
(si Meta no acepta los botones, llegan numerados). Con *Domicilio* el bot pide primero el barrio (y avisa ahí si no
hay cobertura); después manda el botón **Ver la carta**, que ya muestra el domicilio y el total. El cliente elige
productos, cantidades y adiciones, toca **Enviar pedido** y vuelve a WhatsApp, donde el bot le muestra su pedido y le
pide la dirección, el nombre y el pago. *Hablar con alguien* avisa al dueño y deja al bot callado en ese chat 30 minutos
(o hasta que el cliente escriba *hola*).

- Se prende en el panel → **Negocio** → **🍕 Carta virtual**. Ahí también va el número del bot (con el 57) para el
  botón *Volver a WhatsApp*.
- Necesita `URL_PUBLICA` en el servidor (ej: `https://bot-domicilios-whatsapp.onrender.com`). Sin ella, el bot sigue
  pidiendo por el chat.
- Cada link es solo de ese cliente, dura 1 hora (el mensaje lo avisa), sirve una sola vez y deja de servir si pide
  otro. Hay límite de intentos por IP y por link. En la base solo se
  guarda una huella del link, nunca el link.
- La página nunca pone precios: el bot revisa todo (productos, agotados, cantidades, adiciones) y calcula con el menú.
- El cliente puede escribir **chat** para pedir por el chat como antes, o **carta** para cambiar su pedido antes de
  confirmar.
- Probarla con la carta de Bambino's: `python demo.py --bambinos` (abre la demo; el link "Ver la carta" abre la página).

## Variables de entorno

Copia `.env.example` como `.env` y llénalo (en el hosting se ponen como variables de entorno).

| Variable | Para qué |
|---|---|
| `DB_PATH` | archivo de la base de datos (por defecto `pedidos.db`) |
| `WHATSAPP_TOKEN` | token de acceso de Meta (usa un token de *usuario del sistema*, no el temporal de 24 h) |
| `VERIFY_TOKEN` | texto largo y aleatorio que tú eliges para verificar el webhook de Meta (obligatorio) |
| `META_APP_SECRET` | "Clave secreta de la app" en developers.facebook.com → Configuración básica. Con ella se comprueba que cada mensaje viene de Meta (obligatorio: sin ella el webhook rechaza todo) |
| `GRAPH_VERSION` | versión de la API de Meta (por defecto `v23.0`) |
| `PANEL_SECRET_KEY` | texto largo y aleatorio para firmar las sesiones del panel web (sin ella el panel queda apagado) |
| `PANEL_COOKIE_SEGURA` | `1` (por defecto): la cookie del panel solo viaja por HTTPS. Ponlo en `0` solo para probar en tu PC |
| `PROXIES_CONFIABLES` | cuántos proxies hay delante del bot: `1` en Render/Railway, `0` (por defecto) en tu PC |
| `RESPALDOS_DIR` / `RESPALDOS_A_GUARDAR` | carpeta de las copias de seguridad (por defecto `respaldos/`) y cuántas guardar (14) |
| `RESPALDO_HORA` / `ZONA_HORARIA` | desde qué hora se hace la copia diaria (por defecto `4`) y en qué zona horaria (`America/Bogota`) |
| `SITIO_ARCHIVO` | datos de la página pública del restaurante (`/`) y su política de privacidad (`/privacidad`), que Meta pide como sitio web y para poner la App en modo Activo. Por defecto `sitio.json`; sin el archivo, las dos páginas no existen |
| `URL_PUBLICA` | dirección https del bot (ej: `https://bot-domicilios-whatsapp.onrender.com`), para los links de la carta virtual. Sin ella la carta queda apagada |
| `TAREAS_AUTOMATICAS` | `1` (por defecto): copia diaria y vencimiento de links en segundo plano. `0` las apaga |
| `<PREFIJO>_WOMPI_PUBLIC` / `_INTEGRITY` / `_EVENTS` | llaves de Wompi de cada negocio (ej: `DONMARIO_WOMPI_PUBLIC`) |
| `<PREFIJO>_FUDO_KEY` / `_FUDO_SECRET` | llaves de la API de Fudo de cada negocio (Plan Pro). Sin ellas, Fudo queda apagado |
| `FUDO_RUTA_OPERACIONES` / `FUDO_URL_API` | ruta para crear ventas (por defecto `/operations`) y dirección de la API (`https://api.fu.do/v1alpha1`) |
| `DONMARIO_PHONE_ID`, `DONMARIO_DUENO_TEL`, `DONMARIO_PLANTILLA_AVISO`, `DONMARIO_POLITICA_URL` | solo para el negocio de ejemplo: se copian a la base la primera vez que arranca; después se cambian en el panel |

URL de eventos en el panel de Wompi: `https://TU-DOMINIO/webhook-pagos/<id-del-negocio>`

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

- **PostgreSQL**: SQLite (con WAL) alcanza para decenas de restaurantes con este volumen. Todo el SQL está en
  `bot/db.py`, así que el cambio a PostgreSQL se hace en ese único archivo cuando el hosting lo requiera.
- **Cola externa** (Redis + trabajador aparte): la cola actual vive en memoria y pierde lo que estaba en
  espera si el servidor se reinicia. Conviene con mucho volumen.
- **Texto de la política de tratamiento de datos** (Ley 1581): el bot ya muestra el aviso y borra datos; falta
  el documento legal de cada restaurante (su link va en el panel).
