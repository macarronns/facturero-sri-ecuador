"""RIDE: representación impresa en PDF de la factura electrónica.

Se genera leyendo el XML (autorizado o firmado), para que el PDF muestre
exactamente lo que se envió al SRI.
"""
from decimal import Decimal
from io import BytesIO

from lxml import etree
from reportlab.graphics.barcode import code128
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import catalogos

TIPOS_ID = catalogos.TIPOS_IDENTIFICACION
NOMBRES_IVA = {c: d for c, (_t, d) in catalogos.TARIFAS_IVA_VIGENTES.items()}
NOMBRES_IVA.update({"2": "IVA 12 %", "3": "IVA 14 %", "10": "IVA 13 %"})

_base = ParagraphStyle("base", fontName="Helvetica", fontSize=8, leading=10)
_neg = ParagraphStyle("neg", parent=_base, fontName="Helvetica-Bold")
_titulo = ParagraphStyle("tit", parent=_base, fontName="Helvetica-Bold", fontSize=12, leading=15)
_aviso = ParagraphStyle("aviso", parent=_neg, textColor=colors.HexColor("#B00020"), fontSize=9)

BORDE = colors.HexColor("#555555")
GRIS = colors.HexColor("#EEEEEE")


def _t(el, ruta, defecto=""):
    v = el.findtext(ruta)
    return v.strip() if v else defecto


def _p(texto, estilo=_base):
    return Paragraph(str(texto).replace("&", "&amp;").replace("<", "&lt;"), estilo)


def _campo(etiqueta, valor):
    return Paragraph(f"<b>{etiqueta}</b> {str(valor).replace('&', '&amp;').replace('<', '&lt;')}", _base)


def _caja(filas, ancho):
    t = Table([[f] for f in filas], colWidths=[ancho])
    t.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.8, BORDE),
        ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
    ]))
    return t


def _cargar(xml: bytes | str):
    if isinstance(xml, str):
        xml = xml.encode("utf-8")
    raiz = etree.fromstring(xml)
    if raiz.tag != "factura":
        f = raiz.find(".//factura")
        if f is None:
            raise ValueError("El XML no contiene una factura")
        raiz = f
    return raiz


def generar_ride(xml: bytes | str, numero_autorizacion: str | None = None,
                 fecha_autorizacion: str | None = None, vista_previa: bool = False) -> bytes:
    f = _cargar(xml)
    it, inf = f.find("infoTributaria"), f.find("infoFactura")
    clave = _t(it, "claveAcceso")
    ambiente = _t(it, "ambiente")
    numero = f"{_t(it, 'estab')}-{_t(it, 'ptoEmi')}-{_t(it, 'secuencial')}"
    ancho = A4[0] - 24 * mm
    col = (ancho - 6 * mm) / 2

    salida = BytesIO()
    doc = SimpleDocTemplate(salida, pagesize=A4, leftMargin=12 * mm, rightMargin=12 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm,
                            title=f"Factura {numero}", author=_t(it, "razonSocial"))
    hist = []

    if ambiente == "1":
        hist.append(_p("AMBIENTE DE PRUEBAS: ESTE DOCUMENTO NO TIENE VALIDEZ TRIBUTARIA", _aviso))
        hist.append(Spacer(1, 3 * mm))
    if vista_previa:
        hist.append(_p("VISTA PREVIA: ESTO NO ES UNA FACTURA. TODAVÍA NO SE HA EMITIDO NI ENVIADO AL SRI", _aviso))
        hist.append(Spacer(1, 3 * mm))
    elif not numero_autorizacion:
        hist.append(_p("COMPROBANTE NO AUTORIZADO POR EL SRI: NO ENTREGAR AL CLIENTE", _aviso))
        hist.append(Spacer(1, 3 * mm))

    # Emisor (izquierda)
    emisor = [_p(_t(it, "razonSocial"), _titulo)]
    if _t(it, "nombreComercial"):
        emisor.append(_p(_t(it, "nombreComercial"), _neg))
    emisor.append(_campo("Dirección matriz:", _t(it, "dirMatriz")))
    if _t(inf, "dirEstablecimiento"):
        emisor.append(_campo("Dirección sucursal:", _t(inf, "dirEstablecimiento")))
    if _t(inf, "contribuyenteEspecial"):
        emisor.append(_campo("Contribuyente especial Nro:", _t(inf, "contribuyenteEspecial")))
    emisor.append(_campo("Obligado a llevar contabilidad:", _t(inf, "obligadoContabilidad", "NO")))
    if _t(it, "contribuyenteRimpe"):
        emisor.append(_p(_t(it, "contribuyenteRimpe"), _neg))
    if _t(it, "agenteRetencion"):
        emisor.append(_campo("Agente de retención Resolución No.", _t(it, "agenteRetencion")))

    # Datos tributarios (derecha)
    if vista_previa:
        barra, clave = Spacer(1, 2 * mm), "Se asigna al emitir"
    else:
        barra = code128.Code128(clave, barHeight=12 * mm, barWidth=0.235 * mm, humanReadable=False)
    sri = [
        _campo("R.U.C.:", _t(it, "ruc")),
        _p("FACTURA", _titulo),
        _campo("No.", numero),
        _campo("NÚMERO DE AUTORIZACIÓN:", ""),
        _p(numero_autorizacion or "PENDIENTE", _base),
        _campo("FECHA Y HORA DE AUTORIZACIÓN:", fecha_autorizacion or "PENDIENTE"),
        _campo("AMBIENTE:", "PRUEBAS" if ambiente == "1" else "PRODUCCIÓN"),
        _campo("EMISIÓN:", "NORMAL"),
        _campo("CLAVE DE ACCESO:", ""),
        barra,
        _p(clave, ParagraphStyle("clave", parent=_base, fontSize=7, alignment=1)),
    ]
    cabecera = Table([[_caja(emisor, col), _caja(sri, col)]], colWidths=[col + 3 * mm, col + 3 * mm])
    cabecera.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                                  ("LEFTPADDING", (0, 0), (-1, -1), 0),
                                  ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    hist += [cabecera, Spacer(1, 4 * mm)]

    # Comprador
    tipo_id = _t(inf, "tipoIdentificacionComprador")
    comprador = Table([
        [_campo("Razón social / Nombres:", _t(inf, "razonSocialComprador")),
         _campo(f"{TIPOS_ID.get(tipo_id, 'Identificación')}:", _t(inf, "identificacionComprador"))],
        [_campo("Fecha de emisión:", _t(inf, "fechaEmision")),
         _campo("Guía de remisión:", _t(inf, "guiaRemision"))],
        [_campo("Dirección:", _t(inf, "direccionComprador")), ""],
    ], colWidths=[ancho * 0.6, ancho * 0.4])
    comprador.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.8, BORDE),
                                   ("SPAN", (0, 2), (1, 2))]))
    hist += [comprador, Spacer(1, 4 * mm)]

    # Detalle
    filas = [[_p(h, _neg) for h in ("Cód. principal", "Cód. auxiliar", "Cant.", "Descripción",
                                     "Precio unitario", "Descuento", "Precio total")]]
    for d in f.iterfind("detalles/detalle"):
        desc = _t(d, "descripcion")
        extras = [f"{a.get('nombre')}: {a.get('valor')}" for a in d.iterfind("detallesAdicionales/detAdicional")]
        if extras:
            desc += " (" + "; ".join(extras) + ")"
        filas.append([_p(_t(d, "codigoPrincipal")), _p(_t(d, "codigoAuxiliar")),
                      _p(_t(d, "cantidad")), _p(desc), _p(_t(d, "precioUnitario")),
                      _p(_t(d, "descuento")), _p(_t(d, "precioTotalSinImpuesto"))])
    anchos = [22, 20, 14, ancho / mm - 22 - 20 - 14 - 22 - 21 - 22, 22, 21, 22]
    detalle = Table(filas, colWidths=[a * mm for a in anchos], repeatRows=1)
    detalle.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, BORDE), ("BACKGROUND", (0, 0), (-1, 0), GRIS),
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (4, 1), (-1, -1), "RIGHT"),
    ]))
    hist += [detalle, Spacer(1, 4 * mm)]

    # Totales por tarifa
    bases = {}
    valores = {}
    for ti in inf.iterfind("totalConImpuestos/totalImpuesto"):
        if _t(ti, "codigo") != catalogos.IMPUESTO_IVA:
            continue
        cp = _t(ti, "codigoPorcentaje")
        bases[cp] = Decimal(_t(ti, "baseImponible", "0"))
        valores[cp] = Decimal(_t(ti, "valor", "0"))
    tot = []
    for cp in sorted(bases, key=lambda c: (c in ("0", "6", "7"), c)):
        nombre = NOMBRES_IVA.get(cp, f"código {cp}")
        etiqueta = {"0": "SUBTOTAL 0 %", "6": "SUBTOTAL NO OBJETO DE IVA",
                    "7": "SUBTOTAL EXENTO DE IVA"}.get(cp, f"SUBTOTAL {nombre.replace('IVA ', '')}")
        tot.append((etiqueta, f"{bases[cp]:.2f}"))
    tot += [("SUBTOTAL SIN IMPUESTOS", _t(inf, "totalSinImpuestos")),
            ("TOTAL DESCUENTO", _t(inf, "totalDescuento"))]
    for cp, v in valores.items():
        if cp not in ("0", "6", "7"):
            tot.append((NOMBRES_IVA.get(cp, "IVA").upper(), f"{v:.2f}"))
    tot += [("PROPINA", _t(inf, "propina", "0.00")), ("VALOR TOTAL", _t(inf, "importeTotal"))]
    totales = Table([[_p(a, _neg), _p(b)] for a, b in tot], colWidths=[48 * mm, 24 * mm])
    totales.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, BORDE),
                                 ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                                 ("BACKGROUND", (0, -1), (-1, -1), GRIS)]))

    # Información adicional y formas de pago
    izq = []
    adicionales = [_campo(f"{c.get('nombre')}:", c.text or "") for c in f.iterfind("infoAdicional/campoAdicional")]
    if adicionales:
        izq += [_p("Información adicional", _neg), _caja(adicionales, ancho - 80 * mm), Spacer(1, 3 * mm)]
    pagos = [[_p("Forma de pago", _neg), _p("Valor", _neg)]]
    for p in inf.iterfind("pagos/pago"):
        fp = _t(p, "formaPago")
        texto = f"{fp} - {catalogos.FORMAS_PAGO.get(fp, '')}"
        if _t(p, "plazo"):
            texto += f" ({_t(p, 'plazo')} {_t(p, 'unidadTiempo')})"
        pagos.append([_p(texto), _p(_t(p, "total"))])
    tp = Table(pagos, colWidths=[ancho - 80 * mm - 22 * mm, 22 * mm])
    tp.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, BORDE),
                            ("BACKGROUND", (0, 0), (-1, 0), GRIS),
                            ("ALIGN", (1, 1), (1, -1), "RIGHT")]))
    izq.append(tp)
    pie = Table([[izq, totales]], colWidths=[ancho - 76 * mm, 76 * mm])
    pie.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"),
                             ("LEFTPADDING", (0, 0), (-1, -1), 0),
                             ("ALIGN", (1, 0), (1, 0), "RIGHT")]))
    hist.append(pie)

    doc.build(hist)
    return salida.getvalue()
