"""Тесты SMENA 0.2 (unittest, без сторонних пакетов). Запуск: .venv-smena\\Scripts\\python.exe -m tests
Каждый запуск — своя временная папка данных (SMENA_DATA_DIR): настройки и пресеты автора не трогаются."""
import os
import tempfile

if not os.environ.get("SMENA_DATA_DIR"):
    os.environ["SMENA_DATA_DIR"] = tempfile.mkdtemp(prefix="smena-test-")
