"""Lee facturas electrónicas en XML (las que emites y las que te llegan de proveedores).

Acepta el XML tal como lo descarga el portal del SRI (envuelto en <autorizacion>
con el comprobante dentro de un CDATA) o el <factura> directo.
"""
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from lxml import etree

from . import catalogos

# El XML viene de terceros: sin entidades externas ni red.
_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False,
                          remove_blank_text=True)


class XMLNoValido(ValueError):
    pass


@dataclass
class LineaXML:
    codigo: str
    descripcion: str
    cantidad: Decimal
    subtotal: Decimal  # precioTotalSinImpuesto


@dataclass
class FacturaXML:
    clave_acceso: str
    numero: str  # 001-001-000000123
    fecha: date
    emisor_ruc: str
    emisor_nombre: str
    comprador_id: str
    comprador_nombre: str
    subtotal_0: Decimal  # bases con IVA 0 %, no objeto o exento
    subtotal_iva: Decimal  # bases gravadas con IVA
    iva: Decimal
    total: Decimal
    plazo_dias: int | None
    numero_autorizacion: str | None = None
    fecha_autorizacion: str | None = None
    lineas: list[LineaXML] = field(default_factory=list)

    @property
    def subtotal(self) -> Decimal:
        return self.subtotal_0 + self.subtotal_iva


def _dec(nodo, ruta: str, defecto: str = "0") -> Decimal:
    texto = nodo.findtext(ruta)
    try:
        return Decimal((texto or defecto).strip())
    except InvalidOperation:
        raise XMLNoValido(f"Valor no numérico en {ruta}: {texto!r}")


def _factura_raiz(contenido: bytes):
    try:
        raiz = etree.fromstring(contenido.strip(), _PARSER)
    except etree.XMLSyntaxError as exc:
        raise XMLNoValido(f"No es un XML válido ({exc.msg})")
    # Quita namespaces, por si algún sistema los añade.
    for el in raiz.iter():
        if isinstance(el.tag, str) and "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    autorizacion = {}
    if raiz.tag != "factura":
        aut = raiz if raiz.tag == "autorizacion" else raiz.find(".//autorizacion")
        if aut is not None:
            autorizacion = {"numero": (aut.findtext("numeroAutorizacion") or "").strip() or None,
                            "fecha": (aut.findtext("fechaAutorizacion") or "").strip() or None,
                            "estado": (aut.findtext("estado") or "").strip()}
        interno = raiz.find(".//factura")
        if interno is None:
            texto = raiz.findtext(".//comprobante")
            if texto and texto.strip():
                interno, extra = _factura_raiz(texto.strip().encode("utf-8"))
                autorizacion = autorizacion or extra
        if interno is None:
            otros = {"notaCredito": "una nota de crédito", "comprobanteRetencion": "una retención",
                     "notaDebito": "una nota de débito", "guiaRemision": "una guía de remisión",
                     "liquidacionCompra": "una liquidación de compra"}
            for tag, nombre in otros.items():
                if raiz.tag == tag or raiz.find(f".//{tag}") is not None or (
                        f"<{tag}" in (raiz.findtext(".//comprobante") or "")):
                    raise XMLNoValido(f"Es {nombre}; por ahora solo se importan facturas")
            raise XMLNoValido("No se encontró una factura dentro del XML")
        raiz = interno
    return raiz, autorizacion


def leer_factura(contenido: bytes | str) -> FacturaXML:
    if isinstance(contenido, str):
        contenido = contenido.encode("utf-8")
    f, aut = _factura_raiz(contenido)
    if aut.get("estado") and aut["estado"] != "AUTORIZADO":
        raise XMLNoValido(f"El comprobante no está autorizado (estado: {aut['estado']})")
    it, inf = f.find("infoTributaria"), f.find("infoFactura")
    if it is None or inf is None:
        raise XMLNoValido("Falta infoTributaria o infoFactura")
    try:
        fecha = datetime.strptime((inf.findtext("fechaEmision") or "").strip(), "%d/%m/%Y").date()
    except ValueError:
        raise XMLNoValido("Fecha de emisión inválida")

    sub0 = subiva = iva = Decimal("0")
    for ti in inf.findall("totalConImpuestos/totalImpuesto"):
        if (ti.findtext("codigo") or "").strip() != catalogos.IMPUESTO_IVA:
            continue  # ICE, IRBPNR: no son base de IVA
        base, valor = _dec(ti, "baseImponible"), _dec(ti, "valor")
        if valor > 0:
            subiva += base
            iva += valor
        else:
            sub0 += base
    total_sin = _dec(inf, "totalSinImpuestos")
    if sub0 + subiva == 0 and total_sin:
        sub0 = total_sin

    plazo = None
    for p in inf.findall("pagos/pago"):
        texto = (p.findtext("plazo") or "").strip()
        if texto:
            try:
                dias = int(Decimal(texto))
            except InvalidOperation:
                continue
            unidad = (p.findtext("unidadTiempo") or "dias").strip().lower()
            dias *= 30 if unidad.startswith("mes") else 1
            if dias > 0:
                plazo = max(plazo or 0, dias)

    lineas = [LineaXML(codigo=(d.findtext("codigoPrincipal") or d.findtext("codigoInterno") or "").strip(),
                       descripcion=(d.findtext("descripcion") or "").strip(),
                       cantidad=_dec(d, "cantidad"), subtotal=_dec(d, "precioTotalSinImpuesto"))
              for d in f.findall("detalles/detalle")]

    return FacturaXML(
        clave_acceso=(it.findtext("claveAcceso") or "").strip(),
        numero=f"{(it.findtext('estab') or '').strip()}-{(it.findtext('ptoEmi') or '').strip()}-"
               f"{(it.findtext('secuencial') or '').strip()}",
        fecha=fecha,
        emisor_ruc=(it.findtext("ruc") or "").strip(),
        emisor_nombre=(it.findtext("razonSocial") or "").strip(),
        comprador_id=(inf.findtext("identificacionComprador") or "").strip(),
        comprador_nombre=(inf.findtext("razonSocialComprador") or "").strip(),
        subtotal_0=sub0, subtotal_iva=subiva, iva=iva,
        total=_dec(inf, "importeTotal"), plazo_dias=plazo,
        numero_autorizacion=aut.get("numero"), fecha_autorizacion=aut.get("fecha"),
        lineas=lineas,
    )
