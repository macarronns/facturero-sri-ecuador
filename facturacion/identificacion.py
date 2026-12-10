"""Validaciones básicas de identificación del comprador."""


def cedula_valida(cedula: str) -> bool:
    """Cédula ecuatoriana: 10 dígitos, provincia 01-24 o 30, módulo 10."""
    if len(cedula) != 10 or not cedula.isdigit():
        return False
    provincia = int(cedula[:2])
    if not (1 <= provincia <= 24 or provincia == 30):
        return False
    if int(cedula[2]) >= 6:
        return False
    total = 0
    for i, d in enumerate(cedula[:9]):
        v = int(d) * (2 if i % 2 == 0 else 1)
        total += v - 9 if v > 9 else v
    dv = (10 - total % 10) % 10
    return dv == int(cedula[9])


def ruc_formato_valido(ruc: str) -> bool:
    """Solo formato: 13 dígitos y establecimiento distinto de 000.

    No se aplica el dígito verificador porque el SRI ya emite RUC que no lo
    cumplen; la existencia real del RUC la valida el SRI al recibir.
    """
    return len(ruc) == 13 and ruc.isdigit() and ruc[10:] != "000"
