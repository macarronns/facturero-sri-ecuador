"""Reglas del facturero: armar la factura desde clientes y productos, y el stock."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .. import catalogos
from ..modelos import Comprador, FacturaEntrada, Item, Pago
from .db import Cliente, MovimientoStock, Producto

ECUADOR = timezone(timedelta(hours=-5))
ESTADOS_QUE_DESCUENTAN = {"AUTORIZADO", "EN PROCESO", "RECIBIDA", "PENDIENTE_ENVIO"}


def hoy_ecuador() -> date:
    return datetime.now(ECUADOR).date()


def decimal(texto: str | None, nombre: str, defecto: str | None = None) -> Decimal:
    texto = (texto or "").strip().replace(",", ".") or defecto
    try:
        valor = Decimal(texto)
    except (InvalidOperation, TypeError):
        raise ValueError(f"{nombre}: número inválido")
    if not valor.is_finite():
        raise ValueError(f"{nombre}: número inválido")
    return valor


@dataclass
class Linea:
    producto: Producto
    cantidad: Decimal
    descuento: Decimal


def armar_factura(db: Session, cliente_id: int | None, lineas_form: list[tuple[str, str, str]],
                  forma_pago: str, plazo: str | None = None, nota: str | None = None
                  ) -> tuple[FacturaEntrada, list[Linea]]:
    """lineas_form: (producto_id, cantidad, descuento) como llegan del formulario."""
    if cliente_id:
        cli = db.get(Cliente, cliente_id)
        if cli is None or not cli.activo:
            raise ValueError("Cliente no encontrado")
        comprador = Comprador(tipo_identificacion=cli.tipo_identificacion,
                              identificacion=cli.identificacion, razon_social=cli.razon_social,
                              direccion=cli.direccion, email=cli.email)
    else:
        comprador = Comprador(tipo_identificacion="07", identificacion=catalogos.CONSUMIDOR_FINAL_ID,
                              razon_social="CONSUMIDOR FINAL")

    lineas: list[Linea] = []
    for producto_id, cantidad, descuento in lineas_form:
        if not str(producto_id).strip():
            continue
        prod = db.get(Producto, int(producto_id))
        if prod is None or not prod.activo:
            raise ValueError("Producto no encontrado")
        cant = decimal(cantidad, f"Cantidad de {prod.codigo}")
        desc = decimal(descuento, f"Descuento de {prod.codigo}", "0")
        if cant <= 0:
            raise ValueError(f"La cantidad de {prod.codigo} debe ser mayor que cero")
        lineas.append(Linea(prod, cant, desc))
    if not lineas:
        raise ValueError("Agrega al menos un producto")
    verificar_stock(lineas)

    items = [Item(codigo_principal=l.producto.codigo, descripcion=l.producto.descripcion,
                  cantidad=l.cantidad, precio_unitario=l.producto.precio,
                  descuento=l.descuento, codigo_iva=l.producto.codigo_iva) for l in lineas]
    # El pago se arma con el total calculado, así nunca descuadra.
    from ..calculos import calcular
    borrador = FacturaEntrada(fecha_emision=hoy_ecuador(), comprador=comprador, items=items,
                              pagos=[Pago(forma_pago=forma_pago, total=Decimal("0"))])
    total = calcular(borrador).importe_total
    plazo_int = int(plazo) if plazo and str(plazo).strip() else None
    adicional = {"Nota": nota.strip()[:300]} if nota and nota.strip() else {}
    factura = borrador.model_copy(update={
        "pagos": [Pago(forma_pago=forma_pago, total=total, plazo=plazo_int,
                       unidad_tiempo="dias" if plazo_int else None)],
        "info_adicional": adicional,
    })
    return factura, lineas


def verificar_stock(lineas: list[Linea]) -> None:
    pedido: dict[int, Decimal] = {}
    for l in lineas:
        if l.producto.controla_stock:
            pedido[l.producto.id] = pedido.get(l.producto.id, Decimal("0")) + l.cantidad
    for l in lineas:
        p = l.producto
        if p.controla_stock and pedido.get(p.id, 0) > p.stock:
            raise ValueError(f"Stock insuficiente de {p.codigo}: hay {p.stock.normalize():f}, "
                             f"se piden {pedido[p.id].normalize():f}")


def descontar_stock(db: Session, lineas: list[Linea], clave_acceso: str,
                    usuario_id: int | None) -> None:
    """Descuenta en una sola transacción; nunca deja el stock negativo."""
    for l in lineas:
        if not l.producto.controla_stock:
            continue
        r = db.execute(update(Producto)
                       .where(Producto.id == l.producto.id, Producto.stock >= l.cantidad)
                       .values(stock=Producto.stock - l.cantidad))
        if r.rowcount != 1:
            db.rollback()
            raise ValueError(f"Stock insuficiente de {l.producto.codigo}")
        db.add(MovimientoStock(producto_id=l.producto.id, cantidad=-l.cantidad,
                               motivo="Venta", clave_acceso=clave_acceso, usuario_id=usuario_id))
    db.commit()


def ajustar_stock(db: Session, producto: Producto, cantidad: Decimal, motivo: str,
                  usuario_id: int | None) -> None:
    """Entrada (+) o ajuste (-) manual de inventario. Nunca deja el stock negativo."""
    r = db.execute(update(Producto)
                   .where(Producto.id == producto.id, Producto.stock + cantidad >= 0)
                   .values(stock=Producto.stock + cantidad))
    if r.rowcount != 1:
        db.rollback()
        raise ValueError("El ajuste dejaría el stock en negativo")
    db.add(MovimientoStock(producto_id=producto.id, cantidad=cantidad,
                           motivo=motivo[:200] or "Ajuste", usuario_id=usuario_id))
    db.commit()
    db.refresh(producto)


def devolver_stock(db: Session, clave_acceso: str, usuario_id: int | None) -> int:
    """Si el SRI rechaza una factura que ya había descontado, devuelve las unidades (una sola vez)."""
    movs = db.scalars(select(MovimientoStock).where(MovimientoStock.clave_acceso == clave_acceso)).all()
    if not movs or any(m.motivo.startswith("Devolución") for m in movs):
        return 0
    for m in movs:
        db.execute(update(Producto).where(Producto.id == m.producto_id)
                   .values(stock=Producto.stock - m.cantidad))
        db.add(MovimientoStock(producto_id=m.producto_id, cantidad=-m.cantidad,
                               motivo="Devolución: factura rechazada por el SRI",
                               clave_acceso=clave_acceso, usuario_id=usuario_id))
    db.commit()
    return len(movs)


def nombres_clientes(db: Session, identificaciones: set[str]) -> dict[str, str]:
    if not identificaciones:
        return {}
    filas = db.execute(select(Cliente.identificacion, Cliente.razon_social)
                       .where(Cliente.identificacion.in_(identificaciones))).all()
    nombres = {i: n for i, n in filas}
    nombres.setdefault(catalogos.CONSUMIDOR_FINAL_ID, "CONSUMIDOR FINAL")
    return nombres
