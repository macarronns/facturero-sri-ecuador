"""Configuración por variables de entorno (ver .env.example)."""
import json
import os
from dataclasses import dataclass
from pathlib import Path

from .modelos import Emisor


@dataclass
class Config:
    emisor: Emisor
    cert_p12: Path
    cert_clave: str
    ruta_db: str
    ruc_proveedor: str | None


def cargar_env(ruta: str | Path = ".env") -> None:
    """Carga variables de un archivo .env sin pisar las que ya existen.

    Acepta valores con espacios, con o sin comillas, y líneas de comentario.
    """
    ruta = Path(ruta)
    if not ruta.exists():
        return
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        clave, _, valor = linea.partition("=")
        clave, valor = clave.strip(), valor.strip()
        if clave.startswith("export "):
            clave = clave[7:].strip()
        if len(valor) >= 2 and valor[0] == valor[-1] and valor[0] in "\"'":
            valor = valor[1:-1]
        os.environ.setdefault(clave, valor)


def cargar_config() -> Config:
    cargar_env(os.environ.get("FE_ENV", ".env"))
    ruta_emisor = Path(os.environ.get("FE_EMISOR_JSON", "emisor.json"))
    emisor = Emisor.model_validate(json.loads(ruta_emisor.read_text(encoding="utf-8")))
    return Config(
        emisor=emisor,
        cert_p12=Path(os.environ["FE_CERT_P12"]),
        cert_clave=os.environ["FE_CERT_CLAVE"],
        ruta_db=os.environ.get("FE_DB", "facturas.db"),
        ruc_proveedor=os.environ.get("FE_RUC_PROVEEDOR") or None,
    )
