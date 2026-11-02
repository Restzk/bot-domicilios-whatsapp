"""Pruebas de admin.py, respaldos y del vencimiento de links al consultar pedidos."""
import contextlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from werkzeug.security import check_password_hash

import admin
from bot import respaldos
from bot import config, db, dueno
from tests.test_pagos import pedir_con_link


def callado(funcion, *args):
    """Ejecuta un comando de admin.py sin ensuciar la salida de las pruebas. Devuelve lo que imprimió."""
    salida = io.StringIO()
    with contextlib.redirect_stdout(salida):
        funcion(*args)
    return salida.getvalue()


class TestAdmin(unittest.TestCase):
    def test_crear_negocio(self):
        texto = callado(admin.nuevo, "adm-sol", "Pizzería El Sol")
        self.assertIn("ADM_SOL_WOMPI_PUBLIC", texto)
        self.assertEqual(config.NEGOCIOS["adm-sol"]["nombre"], "Pizzería El Sol")

    def test_id_invalido_o_repetido(self):
        with self.assertRaises(SystemExit):
            admin.nuevo("Con Espacios", "X")
        with self.assertRaises(SystemExit):
            admin.nuevo("don-mario", "Otra")  # ya existe

    def test_clave_del_panel(self):
        callado(admin.nuevo, "adm-clave", "Clave")
        with mock.patch("getpass.getpass", side_effect=["clave-segura-123", "clave-segura-123"]):
            callado(admin.clave, "adm-clave")
        self.assertTrue(check_password_hash(db.clave_panel("adm-clave"), "clave-segura-123"))
        with mock.patch("getpass.getpass", side_effect=["corta", "corta"]), self.assertRaises(SystemExit):
            admin.clave("adm-clave")
        with mock.patch("getpass.getpass", side_effect=["clave-segura-123", "otra-distinta"]), \
                self.assertRaises(SystemExit):
            admin.clave("adm-clave")

    def test_telefono_no_se_puede_repetir(self):
        callado(admin.nuevo, "adm-tel-a", "A")
        callado(admin.nuevo, "adm-tel-b", "B")
        callado(admin.telefono, "adm-tel-a", "1112223334")
        self.assertEqual(config.NEGOCIOS["adm-tel-a"]["phone_id"], "1112223334")
        with self.assertRaises(SystemExit):
            admin.telefono("adm-tel-b", "1112223334")          # ya lo usa adm-tel-a
        with self.assertRaises(SystemExit):
            admin.telefono("adm-tel-b", "no-es-un-numero")
        self.assertEqual(config.NEGOCIOS["adm-tel-b"]["phone_id"], "")

    def test_exportar_e_importar(self):
        callado(admin.nuevo, "adm-json", "JSON")
        datos = json.loads(callado(admin.exportar, "adm-json"))
        datos["menu"]["1"]["precio"] = 12345
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump(datos, f)
        try:
            callado(admin.importar, "adm-json", f.name)
        finally:
            os.unlink(f.name)
        self.assertEqual(config.NEGOCIOS["adm-json"]["menu"][1]["precio"], 12345)

    def test_importar_no_deja_robar_el_numero_de_otro(self):
        callado(admin.nuevo, "adm-ladron", "Ladrón")
        datos = json.loads(callado(admin.exportar, "adm-ladron"))
        datos["phone_id"] = config.NEGOCIOS["don-mario"]["phone_id"]
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump(datos, f)
        try:
            with self.assertRaises(SystemExit):
                admin.importar("adm-ladron", f.name)
        finally:
            os.unlink(f.name)


class TestRespaldo(unittest.TestCase):
    def test_copia_completa_y_solo_guarda_las_ultimas(self):
        with tempfile.TemporaryDirectory() as carpeta:
            for i in range(4):  # copias "viejas" con nombres anteriores
                Path(carpeta, f"pedidos-2026010{i}-000000.db").write_bytes(b"")
            copia = respaldos.respaldar(carpeta=carpeta, guardar=2)
            with closing(sqlite3.connect(copia)) as con:
                tablas = {f[0] for f in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({"pedidos", "negocios", "sesiones"} <= tablas)
            self.assertEqual(len(list(Path(carpeta).glob("pedidos-*.db"))), 2)  # la nueva + la más reciente


class TestVencimientoAlConsultar(unittest.TestCase):
    def test_pedidos_no_muestra_links_vencidos(self):
        _, _, pid = pedir_con_link("adm-vencido")
        with db.db() as con:
            con.execute("UPDATE pedidos SET creado=? WHERE id=?", (db.hace_utc(hours=2), pid))
        dueno.manejar("don-mario", config.NEGOCIOS["don-mario"], "pedidos")
        self.assertEqual(db.estado_pedido(pid), "EXPIRADO")


if __name__ == "__main__":
    unittest.main()
