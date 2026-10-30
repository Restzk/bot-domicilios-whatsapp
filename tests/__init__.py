"""Configura un entorno de prueba ANTES de importar el bot (config.py lee las variables al importarse)."""
import logging
import os
import tempfile

logging.disable(logging.CRITICAL)  # los errores provocados a propósito no ensucian la salida
# Vacías a propósito: así un .env real nunca hace que las pruebas manden WhatsApps de verdad
os.environ["WHATSAPP_TOKEN"] = ""
os.environ["DONMARIO_DUENO_TEL"] = "573000000001"

os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="domicilios-test-"), "pruebas.db")
os.environ["VERIFY_TOKEN"] = "mi_token_secreto"
os.environ["META_APP_SECRET"] = "test_app_secret"
os.environ["DONMARIO_PHONE_ID"] = "PHONE_ID_DE_DON_MARIO"
os.environ["DONMARIO_WOMPI_PUBLIC"] = "pub_test_123"
os.environ["DONMARIO_WOMPI_INTEGRITY"] = "test_integrity_secret"
os.environ["DONMARIO_WOMPI_EVENTS"] = "test_events_secret"
