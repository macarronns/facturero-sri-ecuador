from facturacion.calculos import calcular
from facturacion.clave_acceso import generar_clave_acceso
from facturacion.firma import firmar_comprobante, xml_bytes
from facturacion.ride import generar_ride
from facturacion.xml_factura import construir_xml


def _firmado(emisor, factura, llave_y_cert):
    clave = generar_clave_acceso(factura.fecha_emision, "01", emisor.ruc, "1",
                                 "001", "001", "000000001", "12345678")
    raiz = construir_xml(emisor, factura, calcular(factura), clave, "000000001")
    return clave, xml_bytes(firmar_comprobante(raiz, *llave_y_cert))


def test_ride_genera_pdf(emisor, factura, llave_y_cert):
    clave, xml = _firmado(emisor, factura, llave_y_cert)
    pdf = generar_ride(xml, clave, "2026-11-26T10:00:00-05:00")
    assert pdf.startswith(b"%PDF") and len(pdf) > 2000


def test_ride_desde_respuesta_del_sri(emisor, factura, llave_y_cert):
    # El SRI devuelve el comprobante como texto dentro de <autorizacion>
    _, xml = _firmado(emisor, factura, llave_y_cert)
    assert generar_ride(xml.decode("utf-8")).startswith(b"%PDF")
