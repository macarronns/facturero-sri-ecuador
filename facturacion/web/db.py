"""Base de datos de usuarios, clientes y productos con SQLAlchemy.

Hoy usa SQLite en tu Mac; en un servidor basta con cambiar FE_DB_URL a
PostgreSQL (por ejemplo postgresql+psycopg://usuario:clave@host/facturero).
"""
import os
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (Boolean, CheckConstraint, Date, DateTime, ForeignKey, Numeric, String,
                        Text, create_engine, event)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


class Base(DeclarativeBase):
    pass


class Usuario(Base):
    __tablename__ = "usuarios"
    id: Mapped[int] = mapped_column(primary_key=True)
    usuario: Mapped[str] = mapped_column(String(120), unique=True)
    nombre: Mapped[str] = mapped_column(String(200))
    clave_hash: Mapped[str] = mapped_column(String(300))
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class Cliente(Base):
    """Solo los datos que exige el SRI, más el correo para enviar la factura."""
    __tablename__ = "clientes"
    id: Mapped[int] = mapped_column(primary_key=True)
    tipo_identificacion: Mapped[str] = mapped_column(String(2))
    identificacion: Mapped[str] = mapped_column(String(20), unique=True)
    razon_social: Mapped[str] = mapped_column(String(300))
    direccion: Mapped[str | None] = mapped_column(String(300))
    email: Mapped[str | None] = mapped_column(String(300))
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class Producto(Base):
    __tablename__ = "productos"
    __table_args__ = (CheckConstraint("stock >= 0", name="stock_no_negativo"),
                      CheckConstraint("precio >= 0", name="precio_no_negativo"))
    id: Mapped[int] = mapped_column(primary_key=True)
    codigo: Mapped[str] = mapped_column(String(25), unique=True)
    descripcion: Mapped[str] = mapped_column(String(300))
    precio: Mapped[Decimal] = mapped_column(Numeric(18, 6))  # sin IVA
    codigo_iva: Mapped[str] = mapped_column(String(2))
    controla_stock: Mapped[bool] = mapped_column(Boolean, default=False)
    stock: Mapped[Decimal] = mapped_column(Numeric(18, 6), default=Decimal("0"))
    activo: Mapped[bool] = mapped_column(Boolean, default=True)
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class MovimientoStock(Base):
    """Historial de entradas y salidas para saber por qué cambió el stock."""
    __tablename__ = "movimientos_stock"
    id: Mapped[int] = mapped_column(primary_key=True)
    producto_id: Mapped[int] = mapped_column(ForeignKey("productos.id"))
    cantidad: Mapped[Decimal] = mapped_column(Numeric(18, 6))  # + entra, - sale
    motivo: Mapped[str] = mapped_column(String(200))
    clave_acceso: Mapped[str | None] = mapped_column(String(49))
    usuario_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"))
    fecha: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class Borrador(Base):
    """Factura sin emitir: no usa número, no descuenta stock y no va al SRI."""
    __tablename__ = "borradores"
    id: Mapped[int] = mapped_column(primary_key=True)
    cliente_id: Mapped[int | None] = mapped_column(ForeignKey("clientes.id"))
    forma_pago: Mapped[str] = mapped_column(String(2), default="01")
    nota: Mapped[str | None] = mapped_column(String(300))
    lineas: Mapped[str] = mapped_column(Text, default="[]")  # JSON [[producto_id, cantidad, descuento]]
    total: Mapped[str | None] = mapped_column(String(30))
    usuario_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"))
    actualizado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, onupdate=datetime.now)


CATEGORIAS_GASTO = [
    "Mercadería e inventario",
    "Materia prima e insumos",
    "Arriendo",
    "Servicios básicos (luz, agua, internet, teléfono)",
    "Sueldos y beneficios",
    "Aportes al IESS",
    "Honorarios profesionales",
    "Transporte y fletes",
    "Combustible y vehículos",
    "Mantenimiento y reparaciones",
    "Suministros y útiles de oficina",
    "Publicidad",
    "Comisiones y gastos bancarios",
    "Impuestos, tasas y permisos",
    "Equipos y activos",
    "Alimentación",
    "Otros gastos",
]


class Compra(Base):
    """Compra o gasto del negocio (egreso).

    origen = "xml" si vino de la factura electrónica del proveedor, "manual" si se digitó.
    Los valores se guardan sin IVA (subtotales) y aparte el IVA pagado.
    """
    __tablename__ = "compras"
    __table_args__ = (CheckConstraint("subtotal_0 >= 0 AND subtotal_iva >= 0 AND iva >= 0",
                                      name="compra_no_negativa"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    origen: Mapped[str] = mapped_column(String(10), default="manual")
    clave_acceso: Mapped[str | None] = mapped_column(String(49), unique=True)
    numero_autorizacion: Mapped[str | None] = mapped_column(String(49))
    fecha: Mapped[date] = mapped_column(Date, index=True)
    proveedor_identificacion: Mapped[str | None] = mapped_column(String(20))
    proveedor_nombre: Mapped[str] = mapped_column(String(300))
    numero: Mapped[str | None] = mapped_column(String(30))  # 001-001-000000123
    categoria: Mapped[str] = mapped_column(String(100))
    descripcion: Mapped[str | None] = mapped_column(String(500))
    subtotal_0: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    subtotal_iva: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    iva: Mapped[Decimal] = mapped_column(Numeric(18, 2), default=Decimal("0"))
    total: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    detalles: Mapped[str] = mapped_column(Text, default="[]")  # JSON de las líneas del XML
    usuario_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"))
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    @property
    def subtotal(self) -> Decimal:
        return (self.subtotal_0 or Decimal("0")) + (self.subtotal_iva or Decimal("0"))


class Cobro(Base):
    """Marca una factura a crédito como cobrada."""
    __tablename__ = "cobros"
    clave_acceso: Mapped[str] = mapped_column(String(49), primary_key=True)
    fecha: Mapped[date] = mapped_column(Date)
    usuario_id: Mapped[int | None] = mapped_column(ForeignKey("usuarios.id"))
    creado: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


def crear_motor(url: str | None = None):
    url = url or os.environ.get("FE_DB_URL") or f"sqlite:///{os.environ.get('FE_DB', 'facturas.db')}"
    argumentos = {"check_same_thread": False} if url.startswith("sqlite") else {}
    motor = create_engine(url, connect_args=argumentos)
    if url.startswith("sqlite"):
        @event.listens_for(motor, "connect")
        def _pragmas(conexion, _):
            conexion.execute("PRAGMA foreign_keys=ON")
    Base.metadata.create_all(motor)
    return motor


def fabrica_sesiones(motor):
    return sessionmaker(motor, expire_on_commit=False)
