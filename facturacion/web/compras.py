"""Compras y gastos: importar facturas XML de proveedores y registro manual."""
import io
import json
import zipfile
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..lector_xml import FacturaXML, XMLNoValido, leer_factura
from .db import CATEGORIAS_GASTO, Compra
from .negocio import decimal

MAX_ARCHIVO = 2 * 1024 * 1024      # un XML de factura pesa pocos KB
MAX_TOTAL = 15 * 1024 * 1024
MAX_XML = 300
CATEGORIA_INICIAL = CATEGORIAS_GASTO[0]


class ErrorCompra(ValueError):
    pass


@dataclass
class Revision:
    nombre: str
    contenido: bytes
    factura: FacturaXML | None = None
    error: str | None = None
    aviso: str | None = None
    categoria: str = CATEGORIA_INICIAL

    @property
    def importable(self) -> bool:
        return self.factura is not None and self.error is None


def expandir_archivos(archivos: list[tuple[str, bytes]]) -> list[tuple[str, bytes]]:
    """Acepta .xml sueltos o un .zip con XML adentro."""
    salida: list[tuple[str, bytes]] = []
    total = 0
    for nombre, contenido in archivos:
        if nombre.lower().endswith(".zip") or contenido[:4] == b"PK\x03\x04":
            try:
                with zipfile.ZipFile(io.BytesIO(contenido)) as z:
                    for info in z.infolist():
                        if info.is_dir() or not info.filename.lower().endswith(".xml") \
                                or info.filename.startswith("__MACOSX"):
                            continue
                        if info.file_size > MAX_ARCHIVO:
                            salida.append((info.filename, b""))
                            continue
                        total += info.file_size
                        if total > MAX_TOTAL:
                            raise ErrorCompra("Los archivos pasan de 15 MB en total; súbelos en partes")
                        salida.append((info.filename.rsplit("/", 1)[-1], z.read(info)))
            except zipfile.BadZipFile:
                salida.append((nombre, b""))
        else:
            total += len(contenido)
            if total > MAX_TOTAL:
                raise ErrorCompra("Los archivos pasan de 15 MB en total; súbelos en partes")
            salida.append((nombre, contenido))
        if len(salida) > MAX_XML:
            raise ErrorCompra(f"Máximo {MAX_XML} facturas por vez; súbelas en partes")
    return salida


def categoria_sugerida(db: Session, ruc_proveedor: str) -> str:
    """La categoría que usaste la última vez con ese proveedor."""
    ultima = db.scalar(select(Compra.categoria).where(Compra.proveedor_identificacion == ruc_proveedor)
                       .order_by(Compra.creado.desc()).limit(1))
    return ultima or CATEGORIA_INICIAL


def revisar(db: Session, archivos: list[tuple[str, bytes]], ruc_propio: str | None) -> list[Revision]:
    revisiones: list[Revision] = []
    vistas: set[str] = set()
    for nombre, contenido in expandir_archivos(archivos):
        rv = Revision(nombre=nombre, contenido=contenido)
        revisiones.append(rv)
        if not contenido:
            rv.error = "Archivo vacío, dañado o demasiado grande"
            continue
        try:
            fx = rv.factura = leer_factura(contenido)
        except XMLNoValido as exc:
            rv.error = str(exc)
            continue
        if len(fx.clave_acceso) != 49 or not fx.clave_acceso.isdigit():
            rv.error = "La clave de acceso no es válida"
        elif ruc_propio and fx.emisor_ruc == ruc_propio:
            rv.error = "Es una factura que tú emitiste (es una venta, no una compra)"
        elif fx.clave_acceso in vistas:
            rv.error = "Repetida en los archivos que subiste"
        elif db.scalar(select(Compra.id).where(Compra.clave_acceso == fx.clave_acceso)):
            rv.error = "Ya estaba registrada"
        if ruc_propio and not rv.error and fx.comprador_id not in (ruc_propio, ruc_propio[:10]):
            rv.aviso = (f"Está a nombre de {fx.comprador_nombre or fx.comprador_id}, no de tu RUC. "
                        "No sirve como gasto deducible.")
        vistas.add(fx.clave_acceso)
        rv.categoria = categoria_sugerida(db, fx.emisor_ruc)
    return revisiones


def guardar_xml(db: Session, rv: Revision, categoria: str, usuario_id: int | None) -> Compra:
    fx = rv.factura
    if categoria not in CATEGORIAS_GASTO:
        categoria = CATEGORIA_INICIAL
    descripcion = ", ".join(l.descripcion for l in fx.lineas[:5] if l.descripcion)
    if len(fx.lineas) > 5:
        descripcion += f" y {len(fx.lineas) - 5} más"
    compra = Compra(
        origen="xml", clave_acceso=fx.clave_acceso, numero_autorizacion=fx.numero_autorizacion or fx.clave_acceso,
        fecha=fx.fecha, proveedor_identificacion=fx.emisor_ruc, proveedor_nombre=fx.emisor_nombre[:300],
        numero=fx.numero[:30], categoria=categoria, descripcion=descripcion[:500] or None,
        subtotal_0=fx.subtotal_0, subtotal_iva=fx.subtotal_iva, iva=fx.iva, total=fx.total,
        detalles=json.dumps([{"codigo": l.codigo, "descripcion": l.descripcion,
                              "cantidad": str(l.cantidad), "subtotal": str(l.subtotal)}
                             for l in fx.lineas], ensure_ascii=False),
        usuario_id=usuario_id)
    db.add(compra)
    return compra


def datos_manual(form, hoy: date) -> dict:
    """Valida el formulario de compra/gasto manual. Devuelve los campos de Compra."""
    try:
        fecha = date.fromisoformat((form.get("fecha") or "").strip())
    except ValueError:
        raise ErrorCompra("Fecha inválida")
    if fecha > hoy:
        raise ErrorCompra("La fecha no puede ser futura")
    proveedor = (form.get("proveedor_nombre") or "").strip()
    if not proveedor:
        raise ErrorCompra("Escribe el proveedor o a quién le pagaste")
    categoria = form.get("categoria") or ""
    if categoria not in CATEGORIAS_GASTO:
        raise ErrorCompra("Elige una categoría")
    sub0 = decimal(form.get("subtotal_0"), "Valor con IVA 0 %", "0")
    subiva = decimal(form.get("subtotal_iva"), "Valor que paga IVA", "0")
    tarifa = decimal(form.get("tarifa"), "Tarifa", "15")
    if tarifa not in (Decimal("15"), Decimal("5"), Decimal("8")):
        raise ErrorCompra("Tarifa de IVA inválida")
    texto_iva = (form.get("iva") or "").strip()
    iva = decimal(texto_iva, "IVA") if texto_iva else (subiva * tarifa / 100)
    sub0, subiva, iva = (v.quantize(Decimal("0.01")) for v in (sub0, subiva, iva))
    if min(sub0, subiva, iva) < 0:
        raise ErrorCompra("Los valores no pueden ser negativos")
    if sub0 + subiva <= 0:
        raise ErrorCompra("Escribe el valor de la compra o gasto")
    if iva and not subiva:
        raise ErrorCompra("Hay IVA pero ningún valor que pague IVA")
    ident = (form.get("proveedor_identificacion") or "").strip() or None
    if ident and len(ident) > 20:
        raise ErrorCompra("Identificación del proveedor inválida")
    return {"fecha": fecha, "proveedor_nombre": proveedor.upper()[:300], "proveedor_identificacion": ident,
            "numero": (form.get("numero") or "").strip()[:30] or None, "categoria": categoria,
            "descripcion": (form.get("descripcion") or "").strip()[:500] or None,
            "subtotal_0": sub0, "subtotal_iva": subiva, "iva": iva, "total": sub0 + subiva + iva}
