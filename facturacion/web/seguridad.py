"""Contraseñas (scrypt), protección CSRF y clave secreta de la sesión."""
import base64
import hashlib
import hmac
import os
import secrets
from pathlib import Path

N, R, P = 2**14, 8, 1


def hash_clave(clave: str) -> str:
    sal = secrets.token_bytes(16)
    h = hashlib.scrypt(clave.encode(), salt=sal, n=N, r=R, p=P, dklen=32)
    return f"scrypt${N}${R}${P}${base64.b64encode(sal).decode()}${base64.b64encode(h).decode()}"


def verificar_clave(clave: str, guardado: str) -> bool:
    try:
        _, n, r, p, sal, h = guardado.split("$")
        calc = hashlib.scrypt(clave.encode(), salt=base64.b64decode(sal), n=int(n),
                              r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(calc, base64.b64decode(h))
    except (ValueError, TypeError):
        return False


def clave_secreta() -> str:
    """FE_SECRET_KEY del .env; si no existe, se crea una y se guarda en .clave_sesion."""
    if os.environ.get("FE_SECRET_KEY"):
        return os.environ["FE_SECRET_KEY"]
    archivo = Path(os.environ.get("FE_SECRET_FILE", ".clave_sesion"))
    if archivo.exists():
        return archivo.read_text().strip()
    valor = secrets.token_urlsafe(48)
    archivo.write_text(valor)
    archivo.chmod(0o600)
    return valor


def token_csrf(sesion: dict) -> str:
    if "csrf" not in sesion:
        sesion["csrf"] = secrets.token_urlsafe(32)
    return sesion["csrf"]


def csrf_valido(sesion: dict, enviado: str | None) -> bool:
    esperado = sesion.get("csrf")
    return bool(esperado and enviado and hmac.compare_digest(esperado, enviado))
