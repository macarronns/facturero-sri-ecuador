"""Cálculo de subtotales, IVA y totales con redondeo a 2 decimales."""
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from . import catalogos
from .modelos import FacturaEntrada

DOS = Decimal("0.01")


def r2(valor: Decimal) -> Decimal:
    return valor.quantize(DOS, rounding=ROUND_HALF_UP)


@dataclass
class LineaCalculada:
    base: Decimal
    tarifa: Decimal
    iva: Decimal


@dataclass
class TotalImpuesto:
    codigo_porcentaje: str
    tarifa: Decimal
    base: Decimal
    valor: Decimal


@dataclass
class Totales:
    lineas: list[LineaCalculada]
    impuestos: list[TotalImpuesto]
    total_sin_impuestos: Decimal
    total_descuento: Decimal
    total_iva: Decimal
    propina: Decimal
    importe_total: Decimal
    errores: list[str] = field(default_factory=list)


def calcular(factura: FacturaEntrada) -> Totales:
    lineas: list[LineaCalculada] = []
    bases: dict[str, Decimal] = {}
    for item in factura.items:
        tarifa = catalogos.TARIFAS_IVA_VIGENTES[item.codigo_iva][0]
        base = r2(item.cantidad * item.precio_unitario - item.descuento)
        if base < 0:
            raise ValueError(f"El descuento supera el valor del ítem {item.codigo_principal}")
        lineas.append(LineaCalculada(base=base, tarifa=tarifa, iva=r2(base * tarifa / 100)))
        bases[item.codigo_iva] = bases.get(item.codigo_iva, Decimal("0")) + base

    impuestos = []
    for codigo, base in sorted(bases.items()):
        tarifa = catalogos.TARIFAS_IVA_VIGENTES[codigo][0]
        impuestos.append(TotalImpuesto(codigo, tarifa, r2(base), r2(base * tarifa / 100)))

    total_sin_impuestos = r2(sum((l.base for l in lineas), Decimal("0")))
    total_descuento = r2(sum((i.descuento for i in factura.items), Decimal("0")))
    total_iva = r2(sum((t.valor for t in impuestos), Decimal("0")))
    propina = r2(factura.propina)
    importe_total = total_sin_impuestos + total_iva + propina

    errores = []
    if propina > r2(total_sin_impuestos * Decimal("0.10")):
        errores.append("La propina no puede superar el 10 % del subtotal")
    total_pagos = r2(sum((p.total for p in factura.pagos), Decimal("0")))
    if total_pagos != importe_total:
        errores.append(
            f"La suma de pagos ({total_pagos}) no coincide con el importe total ({importe_total})"
        )
    if (
        factura.comprador.tipo_identificacion == "07"
        and importe_total > catalogos.LIMITE_CONSUMIDOR_FINAL
    ):
        errores.append(
            "Facturas de más de USD 50 deben identificar al comprador (no consumidor final)"
        )
    return Totales(lineas, impuestos, total_sin_impuestos, total_descuento,
                   total_iva, propina, importe_total, errores)
