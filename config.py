"""
config.py

Manejo de preferencias persistentes (modelo, idioma, carpeta de salida)
y almacenamiento opcional y seguro del token de Hugging Face usando el
Administrador de credenciales de Windows (via la libreria "keyring"),
cuando esta disponible.
"""

import json
import os

CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".audiodescripciones")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")

KEYRING_SERVICE = "AudiodescripcionesApp"
KEYRING_USER = "hf_token"

try:
    import keyring
    _HAS_KEYRING = True
except ImportError:
    _HAS_KEYRING = False


def keyring_available() -> bool:
    return _HAS_KEYRING


def load_preferences() -> dict:
    if not os.path.exists(CONFIG_FILE):
        return {}
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}


def save_preferences(prefs: dict) -> None:
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(prefs, f, ensure_ascii=False, indent=2)


def load_token() -> str:
    if not _HAS_KEYRING:
        return ""
    try:
        return keyring.get_password(KEYRING_SERVICE, KEYRING_USER) or ""
    except Exception:
        return ""


def save_token(token: str) -> None:
    if not _HAS_KEYRING:
        return
    try:
        keyring.set_password(KEYRING_SERVICE, KEYRING_USER, token)
    except Exception:
        pass


def clear_token() -> None:
    if not _HAS_KEYRING:
        return
    try:
        keyring.delete_password(KEYRING_SERVICE, KEYRING_USER)
    except Exception:
        pass
