from decimal import Decimal

import pytest
from pydantic import ValidationError

from facturacion.calculos import calcular
from facturacion.identificacion import cedula_valida
from facturacion.modelos import Comprador, Item


def test_cedula():
    assert cedula_valida("1710034065")
    assert not cedula_valida("1710034066")
    assert not cedula_valida("9910034065")


def test_tarifas_derogadas_rechazadas():
    for codigo in ("2", "3"):
        with pytest.raises(ValidationError, match="derogada"):
            Item(codigo_principal="X", descripcion="X", cantidad=1,
                 precio_unitario=1, codigo_iva=codigo)


def test_consumidor_final_identificacion():
    c = Comprador(tipo_identificacion="07", identificacion="9999999999999", razon_social="x")
    assert c.razon_social == "CONSUMIDOR FINAL"
    with pytest.raises(ValidationError):
        Comprador(tipo_identificacion="07", identificacion="1710034065", razon_social="x")


def test_totales(factura):
    t = calcular(factura)
    assert t.total_sin_impuestos == Decimal("25.50")
    assert [(i.codigo_porcentaje, i.base, i.valor) for i in t.impuestos] == [
        ("0", Decimal("5.50"), Decimal("0.00")),
        ("4", Decimal("20.00"), Decimal("3.00")),
    ]
    assert t.importe_total == Decimal("28.50")
    assert t.errores == []


def test_pagos_deben_cuadrar(factura):
    factura.pagos[0].total = Decimal("10")
    assert any("pagos" in e for e in calcular(factura).errores)


def test_consumidor_final_mas_de_50(factura):
    factura.comprador = Comprador(tipo_identificacion="07",
                                  identificacion="9999999999999", razon_social="x")
    factura.items[0].cantidad = Decimal("10")
    factura.pagos[0].total = Decimal("120.50")
    assert any("USD 50" in e for e in calcular(factura).errores)
