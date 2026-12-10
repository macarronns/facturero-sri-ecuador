"""Códigos del SRI (ficha técnica 2.34). Solo se aceptan las tarifas vigentes."""
from decimal import Decimal

TIPO_COMPROBANTE_FACTURA = "01"

AMBIENTE_PRUEBAS = "1"
AMBIENTE_PRODUCCION = "2"

# Tabla 6: tipo de identificación del comprador
TIPOS_IDENTIFICACION = {
    "04": "RUC",
    "05": "Cédula",
    "06": "Pasaporte",
    "07": "Consumidor final",
    "08": "Identificación del exterior",
}
CONSUMIDOR_FINAL_ID = "9999999999999"
LIMITE_CONSUMIDOR_FINAL = Decimal("50.00")

# Tabla 16: códigos de impuesto
IMPUESTO_IVA = "2"
IMPUESTO_ICE = "3"
IMPUESTO_IRBPNR = "5"

# Tabla 17: tarifas de IVA. codigoPorcentaje -> (tarifa %, descripción)
# Los códigos 2 (12 %) y 3 (14 %) siguen en la tabla del SRI pero están derogados:
# se rechazan a propósito para no emitir con tarifas que ya no aplican.
TARIFAS_IVA_VIGENTES = {
    "0": (Decimal("0"), "IVA 0 %"),
    "4": (Decimal("15"), "IVA 15 %"),
    "5": (Decimal("5"), "IVA 5 %"),
    "6": (Decimal("0"), "No objeto de impuesto"),
    "7": (Decimal("0"), "Exento de IVA"),
    "8": (Decimal("8"), "IVA diferenciado (turismo, solo en fechas por decreto)"),
}
TARIFAS_IVA_DEROGADAS = {"2": "12 %", "3": "14 %"}

# Formas de pago (fuente secundaria, pendiente de confirmar con la ficha oficial)
FORMAS_PAGO = {
    "01": "Sin utilización del sistema financiero",
    "15": "Compensación de deudas",
    "16": "Tarjeta de débito",
    "17": "Dinero electrónico",
    "18": "Tarjeta prepago",
    "19": "Tarjeta de crédito",
    "20": "Otros con utilización del sistema financiero",
    "21": "Endoso de títulos",
}
