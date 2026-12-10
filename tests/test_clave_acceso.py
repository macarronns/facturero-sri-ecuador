from datetime import date

import pytest

from facturacion.clave_acceso import digito_verificador, generar_clave_acceso, validar_clave_acceso


def test_ejemplo_de_la_ficha_tecnica():
    # Ficha 2.34: la cadena 41261533 suma 104 con pesos 3,2,7,6,5,4,3,2 -> dígito 6.
    total, peso = 0, 2
    for d in reversed("41261533"):
        total += int(d) * peso
        peso = 2 if peso == 7 else peso + 1
    assert total == 104
    assert 11 - total % 11 == 6


def test_casos_10_y_11():
    # Busca cadenas reales que caigan en residuo 0 (=> 0) y residuo 1 (=> 1)
    vistos = set()
    for n in range(2000):
        base = f"{n:048d}"
        total, peso = 0, 2
        for d in reversed(base):
            total += int(d) * peso
            peso = 2 if peso == 7 else peso + 1
        resto = total % 11
        if resto in (0, 1):
            esperado = 0 if resto == 0 else 1
            assert digito_verificador(base) == esperado
            vistos.add(resto)
    assert vistos == {0, 1}


def test_genera_49_digitos_validos():
    clave = generar_clave_acceso(date(2026, 11, 26), "01", "1790012345001", "1",
                                 "001", "001", "000000123", "12345678")
    assert len(clave) == 49
    assert clave.startswith("26112026" + "01" + "1790012345001" + "1" + "001001" + "000000123")
    assert validar_clave_acceso(clave)
    assert not validar_clave_acceso(clave[:48] + str((int(clave[48]) + 1) % 10))


def test_longitudes_exactas():
    with pytest.raises(ValueError):
        generar_clave_acceso(date(2026, 11, 26), "01", "1790012345001", "1",
                             "001", "001", "123", "12345678")
