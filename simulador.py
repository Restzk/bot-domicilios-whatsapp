"""
SIMULADOR: conversa con el bot desde la terminal, sin WhatsApp ni cuenta de Meta.
  python simulador.py
  python simulador.py --hora "2026-10-23 19:00"     (para probar horarios)
  python simulador.py --negocio don-mario
Escribe un mensaje que empiece con "!" para hablar como el dueño: !pedidos, !pagado 3, !salio 3, !resumen ...
Escribe "@4.6097,-74.0817" para mandar una ubicación como si fuera el clip de WhatsApp.

WOMPI DE MENTIRA: si no hay llaves de Wompi en el .env, el simulador usa unas de demostración para que
aparezca la opción "Link de pago". Como en la terminal no hay internet de por medio, tú haces de Wompi
con estos comandos (actúan sobre el último pedido con link de este cliente):
  $pagar          el cliente pagó bien             -> Wompi avisa APPROVED con el valor exacto
  $rechazar       la tarjeta fue rechazada         -> Wompi avisa DECLINED
  $monto 1000     se pagó otro valor (en pesos)    -> el pedido queda en REVISAR
  $falso          un impostor finge ser Wompi      -> firma inválida, el bot lo ignora
"""
import os
import sys
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from bot import config, db, dueno, flujo, pagos, textos
from bot.calculos import plata

TELEFONO = "573001234567"
LLAVES_DEMO = {"public_key": "pub_test_DEMO", "integrity_secret": "demo_integrity_secret",
               "events_secret": "demo_events_secret"}


def valor_de(opcion, defecto=None):
    return sys.argv[sys.argv.index(opcion) + 1] if opcion in sys.argv else defecto


def activar_wompi_demo(negocio):
    """Pone llaves de demostración solo en memoria (no toca el .env ni config.py). Devuelve True si las puso."""
    if pagos.link_configurado(negocio):
        return False
    minutos = pagos.minutos_expira(negocio)  # se conserva el tiempo de vencimiento configurado
    negocio["pagos"]["link"] = {**LLAVES_DEMO, "minutos_expira": minutos}
    return True


def evento_wompi(negocio, pedido, estado, monto_centavos, secreto=None):
    """El aviso que mandaría Wompi para este pedido, firmado con el secreto de eventos del negocio
    (o con otro, para simular a un impostor). Solo Wompi y tú conocen ese secreto."""
    return pagos.armar_evento(pedido["referencia"], estado, monto_centavos,
                              secreto or negocio["pagos"]["link"]["events_secret"],
                              tx_id=f"demo-{pedido['id']}-{int(time.time() * 1000)}", timestamp=int(time.time()))


def simular_wompi(negocio_id, negocio, telefono, texto):
    """Ejecuta un comando $... y lo muestra en pantalla, en el mismo orden en que pasaría de verdad."""
    partes = texto[1:].split()
    accion = partes[0].lower() if partes else ""
    if accion not in ("pagar", "rechazar", "monto", "falso"):
        print("\nComandos de Wompi: $pagar, $rechazar, $monto 1000, $falso\n")
        return
    pedido = db.ultimo_pedido(negocio_id, telefono, metodo="link")
    if pedido is None:
        print("\nNo hay pedidos con link de pago. Haz un pedido y elige 'Link de pago'.\n")
        return

    exacto = pedido["total"] * 100
    if accion == "pagar":
        evento, que = evento_wompi(negocio, pedido, "APPROVED", exacto), f"APROBADO por {plata(pedido['total'])}"
    elif accion == "rechazar":
        evento, que = evento_wompi(negocio, pedido, "DECLINED", exacto), "RECHAZADO (tarjeta sin fondos)"
    elif accion == "monto":
        pesos = int(partes[1]) if len(partes) > 1 and partes[1].isdecimal() else 1000
        evento, que = evento_wompi(negocio, pedido, "APPROVED", pesos * 100), f"APROBADO por {plata(pesos)}"
    else:
        evento, que = evento_wompi(negocio, pedido, "APPROVED", exacto, secreto="secreto-que-no-es-el-tuyo"), \
            "APROBADO (pero firmado por un impostor)"

    print(f"\n[Wompi → servidor] Pago del pedido #{pedido['id']}: {que}")
    codigo, resultado = pagos.procesar_evento_pago(negocio_id, evento)  # si hay aviso a cocina, se imprime aquí
    if codigo == 401:
        print("[servidor → Wompi] 401: la firma no coincide, el aviso se ignora. "
              f"El pedido sigue en {db.estado_pedido(pedido['id'])}.\n")
    elif resultado is None:
        print(f"[servidor → Wompi] {codigo}: nada que hacer (aviso repetido o pedido ya resuelto). "
              f"Estado del pedido: {db.estado_pedido(pedido['id'])}.\n")
    else:
        print(f"[servidor → Wompi] {codigo}: recibido. El pedido pasa a {resultado['estado']}.")
        print(f"\nBot (al cliente {pedido['telefono']}) > {textos.texto_resultado_pago(negocio, resultado)}\n")
    return codigo, resultado


def main():
    os.environ["AVISOS_EN_CONSOLA"] = "1"  # aquí no hay WhatsApp: los avisos al negocio se ven en la terminal
    negocio_id = valor_de("--negocio", "don-mario")
    negocio = config.NEGOCIOS[negocio_id]
    demo = activar_wompi_demo(negocio)
    ahora = None
    if "--hora" in sys.argv:
        zona = ZoneInfo(negocio["zona_horaria"])
        ahora = datetime.strptime(valor_de("--hora"), "%Y-%m-%d %H:%M").replace(tzinfo=zona)
        print(f"Hora simulada: {ahora:%A %Y-%m-%d %H:%M}")
    print(f"Simulador de {negocio['nombre']} (Ctrl+C para salir).")
    if demo:
        print("Wompi en MODO DEMO: después de pedir con link, usa $pagar, $rechazar, $monto 1000 o $falso.")
    print()
    while True:
        try:
            texto = input("Cliente > ")
        except (EOFError, KeyboardInterrupt):
            break
        if texto.startswith("$"):
            simular_wompi(negocio_id, negocio, TELEFONO, texto)
            continue
        if texto.startswith("@") and "," in texto:
            lat, lon = texto[1:].split(",", 1)
            print("\nBot >", flujo.recibir_ubicacion(negocio_id, TELEFONO, lat.strip(), lon.strip()), "\n")
            continue
        if texto.startswith("!"):
            resultado = dueno.manejar(negocio_id, negocio, texto[1:], ahora)
            if resultado is None:
                print("\nBot (al dueño) > No es un comando. Escribe !ayuda\n")
                continue
            respuesta, avisos = resultado
            for tel, aviso in avisos:
                print(f"\nBot (al cliente {tel}) > {aviso}")
            print("\nBot (al dueño) >", respuesta, "\n")
            continue
        respuesta = flujo.handle_message(negocio_id, TELEFONO, texto, ahora)
        if respuesta is None:  # pidió hablar con alguien: el bot está callado en su chat
            print("\n(El bot no responde: el cliente está esperando a una persona del local.)\n")
            continue
        print("\nBot >", respuesta, "\n")
        if demo and config.CHECKOUT_WOMPI in respuesta:
            print("(Modo demo: ese link no abre un pago real porque las llaves son de mentira. "
                  "Haz de Wompi: escribe $pagar, $rechazar, $monto 1000 o $falso.)\n")


if __name__ == "__main__":
    main()
