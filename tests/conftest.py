"""Testumgebung: pytest-homeassistant-custom-component bringt ein eigenes Paket custom_components
mit; diese Integration dort zusaetzlich auffindbar machen."""

from pathlib import Path

import custom_components

pytest_plugins = "pytest_homeassistant_custom_component"

_OWN = str(Path(__file__).resolve().parents[1] / "custom_components")
if _OWN not in list(custom_components.__path__):
    custom_components.__path__.append(_OWN)
