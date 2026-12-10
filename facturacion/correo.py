"""Envío por correo del XML y el RIDE de una factura autorizada.

Se configura con variables de entorno (ver .env.example). La contraseña del
correo vive solo en el .env de la máquina, nunca en el código.
"""
import os
import smtplib
import ssl
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from lxml import etree

NOMBRES_CAMPO_CORREO = {"email", "correo", "e-mail", "correo electrónico", "correo electronico"}


@dataclass
class ConfigCorreo:
    host: str
    puerto: int
    usuario: str
    clave: str
    remitente: str
    nombre_remitente: str = ""
    ssl_directo: bool = False  # True para el puerto 465; False usa STARTTLS (587)


def config_correo_desde_entorno() -> ConfigCorreo | None:
    """Devuelve None si el envío de correo no está configurado."""
    host = os.environ.get("FE_SMTP_HOST", "").strip()
    usuario = os.environ.get("FE_SMTP_USUARIO", "").strip()
    clave = os.environ.get("FE_SMTP_CLAVE", "")
    if not (host and usuario and clave):
        return None
    puerto = int(os.environ.get("FE_SMTP_PUERTO", "587"))
    return ConfigCorreo(
        host=host, puerto=puerto, usuario=usuario, clave=clave,
        remitente=os.environ.get("FE_SMTP_REMITENTE", "").strip() or usuario,
        nombre_remitente=os.environ.get("FE_SMTP_NOMBRE", "").strip(),
        ssl_directo=puerto == 465,
    )


def correo_del_comprador(xml: bytes | str) -> str | None:
    """Lee el correo del comprador desde infoAdicional del XML."""
    if isinstance(xml, str):
        xml = xml.encode("utf-8")
    raiz = etree.fromstring(xml)
    for campo in raiz.iter("campoAdicional"):
        if (campo.get("nombre") or "").strip().lower() in NOMBRES_CAMPO_CORREO:
            valor = (campo.text or "").strip()
            # Puede venir más de un correo separado por coma o punto y coma
            correos = [c.strip() for c in valor.replace(";", ",").split(",") if "@" in c]
            if correos:
                return ", ".join(correos)
    return None


def armar_mensaje(cfg: ConfigCorreo, destinatario: str, razon_social_emisor: str,
                  numero: str, clave_acceso: str, importe_total: str,
                  xml_autorizado: bytes, pdf: bytes) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = formataddr((cfg.nombre_remitente or razon_social_emisor, cfg.remitente))
    msg["To"] = destinatario
    msg["Subject"] = f"Factura electrónica {numero} de {razon_social_emisor}"
    msg["Message-ID"] = make_msgid()
    msg.set_content(
        f"Estimado cliente:\n\n"
        f"Adjuntamos su factura electrónica No. {numero} por un total de USD {importe_total}, "
        f"autorizada por el SRI.\n\n"
        f"Clave de acceso: {clave_acceso}\n\n"
        f"Puede verificarla en el portal del SRI con la clave de acceso.\n\n"
        f"{razon_social_emisor}\n"
    )
    msg.add_attachment(xml_autorizado, maintype="application", subtype="xml",
                       filename=f"{clave_acceso}.xml")
    msg.add_attachment(pdf, maintype="application", subtype="pdf",
                       filename=f"RIDE-{numero}.pdf")
    return msg


def enviar(cfg: ConfigCorreo, msg: EmailMessage, timeout: float = 30) -> None:
    contexto = ssl.create_default_context()
    if cfg.ssl_directo:
        with smtplib.SMTP_SSL(cfg.host, cfg.puerto, context=contexto, timeout=timeout) as s:
            s.login(cfg.usuario, cfg.clave)
            s.send_message(msg)
    else:
        with smtplib.SMTP(cfg.host, cfg.puerto, timeout=timeout) as s:
            s.starttls(context=contexto)
            s.login(cfg.usuario, cfg.clave)
            s.send_message(msg)
