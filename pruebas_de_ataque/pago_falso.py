import requests
# SI QUIERO VER ALGO SOBRE EL CODIGO SIEMPRE COPIAR LOS MISMOS DATOS Y ESTRUCTURAS DEL CODIGO ORIGINAL
# Se hace pasar por Wompi: manda un aviso de pago aprobado inventado, con una firma falsa.
# El bot debe responder 401 (no autorizado) y el pedido debe seguir sin pagar.
URL = "http://127.0.0.1:5000/webhook-pagos/demo"
REFERENCIA = "demo-fb631f6b5d"   # cualquier referencia: el bot revisa la firma antes de buscar el pedido
total_pedido = 140000
centavos = 100
aviso = {
    'event': 'transaction.updated',
    'data': {
        'transaction': {
            'id': 'falso-001',
            'reference': REFERENCIA,
            'status': 'APPROVED',
            'amount_in_cents': total_pedido * centavos,
            'currency': 'COP'
        }
    },
    'timestamp': 2,
    'signature': {
        'properties': ['transaction.id',
                       'transaction.status',
                       'transaction.amount_in_cents'],
        'checksum': 'falso-checksum'
    }
}
respuesta = requests.post(URL, json=aviso, timeout=5)
print(f"El servidor respondió {respuesta.status_code}")
if respuesta.status_code == 401:
    print('El bot rechazó el pago falso.')
elif respuesta.status_code == 200:
    print('¡PELIGRO! El bot aceptó un pago falso.')
else:
    print('Respuesta inesperada, revisa arriba')
