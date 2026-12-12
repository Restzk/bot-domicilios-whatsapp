"""Configuración de gunicorn (se carga sola al arrancar desde esta carpeta)."""


def post_worker_init(worker):
    """Corre dentro de cada worker, ya con la app cargada y después del fork. Aquí (y no al importar app.py)
    arranca el hilo de tareas automáticas: ver tareas.bajo_gunicorn()."""
    from bot import tareas
    tareas.iniciar()
