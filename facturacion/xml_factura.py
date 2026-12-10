"""Generación del XML de factura, esquema versión 1.1.0."""
from lxml import etree

from . import catalogos
from .calculos import Totales
from .modelos import Emisor, FacturaEntrada

VERSION_XML = "1.1.0"
MAX_INFO_ADICIONAL = 15


def _sub(padre, tag, texto=None, **attrs):
    el = etree.SubElement(padre, tag, **attrs)
    if texto is not None:
        el.text = str(texto)
    return el


def _dec(valor, decimales=2):
    return f"{valor:.{decimales}f}"


def _dec6(valor):
    """Cantidad y precio: hasta 6 decimales, sin ceros sobrantes más allá de 2."""
    texto = f"{valor:.6f}".rstrip("0")
    entero, _, frac = texto.partition(".")
    return f"{entero}.{frac.ljust(2, '0')}"


def construir_xml(
    emisor: Emisor,
    factura: FacturaEntrada,
    totales: Totales,
    clave_acceso: str,
    secuencial: str,
    ruc_proveedor: str | None = None,
) -> etree._Element:
    if totales.errores:
        raise ValueError("; ".join(totales.errores))

    raiz = etree.Element("factura", id="comprobante", version=VERSION_XML)

    it = _sub(raiz, "infoTributaria")
    _sub(it, "ambiente", emisor.ambiente)
    _sub(it, "tipoEmision", "1")
    _sub(it, "razonSocial", emisor.razon_social)
    if emisor.nombre_comercial:
        _sub(it, "nombreComercial", emisor.nombre_comercial)
    _sub(it, "ruc", emisor.ruc)
    _sub(it, "claveAcceso", clave_acceso)
    _sub(it, "codDoc", catalogos.TIPO_COMPROBANTE_FACTURA)
    _sub(it, "estab", emisor.estab)
    _sub(it, "ptoEmi", emisor.pto_emi)
    _sub(it, "secuencial", secuencial)
    _sub(it, "dirMatriz", emisor.direccion_matriz)
    if emisor.agente_retencion:
        _sub(it, "agenteRetencion", emisor.agente_retencion)
    if emisor.contribuyente_rimpe:
        _sub(it, "contribuyenteRimpe", emisor.contribuyente_rimpe)

    inf = _sub(raiz, "infoFactura")
    _sub(inf, "fechaEmision", factura.fecha_emision.strftime("%d/%m/%Y"))
    if emisor.direccion_establecimiento:
        _sub(inf, "dirEstablecimiento", emisor.direccion_establecimiento)
    if emisor.contribuyente_especial:
        _sub(inf, "contribuyenteEspecial", emisor.contribuyente_especial)
    _sub(inf, "obligadoContabilidad", "SI" if emisor.obligado_contabilidad else "NO")
    c = factura.comprador
    _sub(inf, "tipoIdentificacionComprador", c.tipo_identificacion)
    _sub(inf, "razonSocialComprador", c.razon_social)
    _sub(inf, "identificacionComprador", c.identificacion)
    if c.direccion:
        _sub(inf, "direccionComprador", c.direccion)
    _sub(inf, "totalSinImpuestos", _dec(totales.total_sin_impuestos))
    _sub(inf, "totalDescuento", _dec(totales.total_descuento))
    tci = _sub(inf, "totalConImpuestos")
    for t in totales.impuestos:
        ti = _sub(tci, "totalImpuesto")
        _sub(ti, "codigo", catalogos.IMPUESTO_IVA)
        _sub(ti, "codigoPorcentaje", t.codigo_porcentaje)
        _sub(ti, "baseImponible", _dec(t.base))
        _sub(ti, "valor", _dec(t.valor))
    _sub(inf, "propina", _dec(totales.propina))
    _sub(inf, "importeTotal", _dec(totales.importe_total))
    _sub(inf, "moneda", "DOLAR")
    pagos = _sub(inf, "pagos")
    for p in factura.pagos:
        pe = _sub(pagos, "pago")
        _sub(pe, "formaPago", p.forma_pago)
        _sub(pe, "total", _dec(p.total))
        if p.plazo is not None:
            _sub(pe, "plazo", p.plazo)
            _sub(pe, "unidadTiempo", p.unidad_tiempo or "dias")

    detalles = _sub(raiz, "detalles")
    for item, linea in zip(factura.items, totales.lineas):
        d = _sub(detalles, "detalle")
        _sub(d, "codigoPrincipal", item.codigo_principal)
        if item.codigo_auxiliar:
            _sub(d, "codigoAuxiliar", item.codigo_auxiliar)
        _sub(d, "descripcion", item.descripcion)
        _sub(d, "cantidad", _dec6(item.cantidad))
        _sub(d, "precioUnitario", _dec6(item.precio_unitario))
        _sub(d, "descuento", _dec(item.descuento))
        _sub(d, "precioTotalSinImpuesto", _dec(linea.base))
        if item.detalles_adicionales:
            da = _sub(d, "detallesAdicionales")
            for nombre, valor in item.detalles_adicionales.items():
                _sub(da, "detAdicional", nombre=nombre, valor=valor[:300])
        imps = _sub(d, "impuestos")
        imp = _sub(imps, "impuesto")
        _sub(imp, "codigo", catalogos.IMPUESTO_IVA)
        _sub(imp, "codigoPorcentaje", item.codigo_iva)
        _sub(imp, "tarifa", _dec(linea.tarifa))
        _sub(imp, "baseImponible", _dec(linea.base))
        _sub(imp, "valor", _dec(linea.iva))

    adicionales = dict(factura.info_adicional)
    if c.email:
        adicionales.setdefault("Email", c.email)
    if ruc_proveedor:
        adicionales["RUC Proveedor"] = ruc_proveedor
    if len(adicionales) > MAX_INFO_ADICIONAL:
        raise ValueError("Máximo 15 campos en infoAdicional")
    if adicionales:
        ia = _sub(raiz, "infoAdicional")
        for nombre, valor in adicionales.items():
            _sub(ia, "campoAdicional", valor[:300], nombre=nombre)

    return raiz
