"""Modelos de datos de la factura."""
from datetime import date
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from . import catalogos
from .identificacion import cedula_valida, ruc_formato_valido


class Emisor(BaseModel):
    ruc: str = Field(min_length=13, max_length=13)
    razon_social: str = Field(max_length=300)
    nombre_comercial: str | None = Field(default=None, max_length=300)
    direccion_matriz: str = Field(max_length=300)
    direccion_establecimiento: str | None = Field(default=None, max_length=300)
    estab: str = Field(pattern=r"^\d{3}$")
    pto_emi: str = Field(pattern=r"^\d{3}$")
    obligado_contabilidad: bool = False
    contribuyente_especial: str | None = Field(default=None, pattern=r"^\d{3,5}$")
    contribuyente_rimpe: str | None = Field(
        default=None,
        description='Leyenda RIMPE, por ejemplo "CONTRIBUYENTE RÉGIMEN RIMPE"',
    )
    agente_retencion: str | None = Field(default=None, pattern=r"^\d{1,8}$")
    ambiente: Literal["1", "2"] = catalogos.AMBIENTE_PRUEBAS

    @field_validator("ruc")
    @classmethod
    def _ruc(cls, v: str) -> str:
        if not ruc_formato_valido(v):
            raise ValueError("RUC del emisor con formato inválido")
        return v


class Comprador(BaseModel):
    """Solo los datos que exige el SRI; no se guardan datos personales extra."""

    tipo_identificacion: Literal["04", "05", "06", "07", "08"]
    identificacion: str = Field(max_length=20)
    razon_social: str = Field(max_length=300)
    direccion: str | None = Field(default=None, max_length=300)
    email: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def _validar(self):
        t, ident = self.tipo_identificacion, self.identificacion
        if t == "07":
            if ident != catalogos.CONSUMIDOR_FINAL_ID:
                raise ValueError("Consumidor final usa la identificación 9999999999999")
            self.razon_social = "CONSUMIDOR FINAL"
        elif t == "05" and not cedula_valida(ident):
            raise ValueError("Cédula inválida")
        elif t == "04" and not ruc_formato_valido(ident):
            raise ValueError("RUC del comprador con formato inválido")
        return self


class Item(BaseModel):
    codigo_principal: str = Field(max_length=25)
    codigo_auxiliar: str | None = Field(default=None, max_length=25)
    descripcion: str = Field(max_length=300)
    cantidad: Decimal = Field(gt=0)
    precio_unitario: Decimal = Field(ge=0)
    descuento: Decimal = Field(default=Decimal("0"), ge=0)
    codigo_iva: str = Field(description="codigoPorcentaje de la tabla 17")
    detalles_adicionales: dict[str, str] = Field(default_factory=dict)

    @field_validator("cantidad", "precio_unitario")
    @classmethod
    def _seis_decimales(cls, v: Decimal) -> Decimal:
        if v.as_tuple().exponent < -6:
            raise ValueError("Máximo 6 decimales en cantidad y precio unitario")
        return v

    @field_validator("codigo_iva")
    @classmethod
    def _tarifa(cls, v: str) -> str:
        if v in catalogos.TARIFAS_IVA_DEROGADAS:
            raise ValueError(
                f"La tarifa {catalogos.TARIFAS_IVA_DEROGADAS[v]} (código {v}) está derogada"
            )
        if v not in catalogos.TARIFAS_IVA_VIGENTES:
            raise ValueError(f"Código de tarifa de IVA desconocido: {v}")
        return v

    @field_validator("detalles_adicionales")
    @classmethod
    def _max_tres(cls, v: dict[str, str]) -> dict[str, str]:
        if len(v) > 3:
            raise ValueError("Máximo 3 detalles adicionales por ítem")
        return v


class Pago(BaseModel):
    forma_pago: str
    total: Decimal = Field(ge=0)
    plazo: int | None = None
    unidad_tiempo: str | None = None

    @field_validator("forma_pago")
    @classmethod
    def _forma(cls, v: str) -> str:
        if v not in catalogos.FORMAS_PAGO:
            raise ValueError(f"Forma de pago desconocida: {v}")
        return v


class FacturaEntrada(BaseModel):
    fecha_emision: date
    comprador: Comprador
    items: list[Item] = Field(min_length=1)
    pagos: list[Pago] = Field(min_length=1)
    propina: Decimal = Field(default=Decimal("0"), ge=0)
    info_adicional: dict[str, str] = Field(default_factory=dict)
