"""Pruebas de que un fork (gunicorn con --preload) no deja al hijo con hilos, filas o candados heredados rotos."""
import os
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from bot import cola, fudo, tareas


def en_hijo(funcion):
    """Corre funcion() en un proceso hijo (fork de verdad) y devuelve su resultado."""
    leer, escribir = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            os.write(escribir, b"1" if funcion() else b"0")
        finally:
            os._exit(0)
    os.close(escribir)
    resultado = os.read(leer, 1)
    os.close(leer)
    os.waitpid(pid, 0)
    return resultado == b"1"


@unittest.skipUnless(hasattr(os, "fork"), "os.fork solo existe en Linux/Mac (el servidor)")
class TestForkSeguro(unittest.TestCase):
    def test_el_hijo_no_hereda_las_filas_de_la_cola(self):
        cola._filas.extend(ThreadPoolExecutor(max_workers=1) for _ in range(cola.FILAS))
        try:
            self.assertTrue(en_hijo(lambda: cola._filas == []))
        finally:
            for fila in cola._filas:
                fila.shutdown()
            cola._filas.clear()

    def test_el_hijo_no_hereda_un_candado_de_fudo_cerrado(self):
        fudo._candado.acquire()  # como si otro hilo lo tuviera justo al hacer el fork
        try:
            def hijo():
                return fudo._candado.acquire(timeout=2)
            self.assertTrue(en_hijo(hijo))
        finally:
            fudo._candado.release()

    def test_el_hijo_arranca_su_propio_hilo_de_tareas(self):
        with mock.patch.object(tareas, "_hilo", object()):
            self.assertTrue(en_hijo(lambda: tareas._hilo is None))

    def test_bajo_gunicorn_se_detecta_por_el_programa(self):
        with mock.patch.object(sys, "argv", ["/x/.venv/bin/gunicorn", "app:app"]):
            self.assertTrue(tareas.bajo_gunicorn())
        with mock.patch.object(sys, "argv", ["python", "app.py"]):
            self.assertFalse(tareas.bajo_gunicorn())


if __name__ == "__main__":
    unittest.main()
