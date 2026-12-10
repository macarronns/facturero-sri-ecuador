"""Clave de acceso de 49 dígitos (ficha técnica SRI 2.34, tabla 1)."""
from datetime import date


def digito_verificador(cadena48: str) -> int:
    """Módulo 11 con pesos 2..7 aplicados de derecha a izquierda."""
    if len(cadena48) != 48 or not cadena48.isdigit():
        raise ValueError("Se esperan 48 dígitos para calcular el dígito verificador")
    total = 0
    peso = 2
    for d in reversed(cadena48):
        total += int(d) * peso
        peso = 2 if peso == 7 else peso + 1
    dv = 11 - (total % 11)
    if dv == 11:
        return 0
    if dv == 10:
        return 1
    return dv


def generar_clave_acceso(
    fecha_emision: date,
    tipo_comprobante: str,
    ruc: str,
    ambiente: str,
    estab: str,
    pto_emi: str,
    secuencial: str,
    codigo_numerico: str,
    tipo_emision: str = "1",
) -> str:
    partes = {
        "tipo_comprobante": (tipo_comprobante, 2),
        "ruc": (ruc, 13),
        "ambiente": (ambiente, 1),
        "estab": (estab, 3),
        "pto_emi": (pto_emi, 3),
        "secuencial": (secuencial, 9),
        "codigo_numerico": (codigo_numerico, 8),
        "tipo_emision": (tipo_emision, 1),
    }
    for nombre, (valor, largo) in partes.items():
        if len(valor) != largo or not valor.isdigit():
            raise ValueError(f"{nombre} debe tener exactamente {largo} dígitos: {valor!r}")
    base = (
        fecha_emision.strftime("%d%m%Y")
        + tipo_comprobante + ruc + ambiente + estab + pto_emi
        + secuencial + codigo_numerico + tipo_emision
    )
    return base + str(digito_verificador(base))


def validar_clave_acceso(clave: str) -> bool:
    return (
        len(clave) == 49
        and clave.isdigit()
        and digito_verificador(clave[:48]) == int(clave[48])
    )
