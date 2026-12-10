import base64
import hashlib

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from lxml import etree

from facturacion.calculos import calcular
from facturacion.clave_acceso import generar_clave_acceso
from facturacion.firma import DS, firmar_comprobante, xml_bytes
from facturacion.xml_factura import construir_xml

NS = {"ds": DS, "etsi": "http://uri.etsi.org/01903/v1.3.2#"}


def _xml(emisor, factura, ruc_proveedor=None):
    clave = generar_clave_acceso(factura.fecha_emision, "01", emisor.ruc, "1",
                                 "001", "001", "000000001", "12345678")
    return construir_xml(emisor, factura, calcular(factura), clave, "000000001", ruc_proveedor)


def test_estructura_xml(emisor, factura):
    raiz = _xml(emisor, factura, ruc_proveedor="0999999999001")
    assert raiz.get("version") == "1.1.0" and raiz.get("id") == "comprobante"
    assert [h.tag for h in raiz] == ["infoTributaria", "infoFactura", "detalles", "infoAdicional"]
    assert raiz.findtext("infoFactura/fechaEmision") == "26/11/2026"
    assert raiz.findtext("infoFactura/importeTotal") == "28.50"
    assert raiz.findtext("detalles/detalle/cantidad") == "2.00"
    assert raiz.findtext(".//campoAdicional[@nombre='RUC Proveedor']") == "0999999999001"
    assert raiz.findtext(".//campoAdicional[@nombre='Email']") == "juan@example.com"
    imp = raiz.find("infoFactura/totalConImpuestos/totalImpuesto[codigoPorcentaje='4']")
    assert imp.findtext("baseImponible") == "20.00" and imp.findtext("valor") == "3.00"


def test_firma_verificable(emisor, factura, llave_y_cert):
    llave, cert = llave_y_cert
    raiz = firmar_comprobante(_xml(emisor, factura), llave, cert)
    # Se verifica sobre los bytes tal como se enviarían al SRI.
    doc = etree.fromstring(xml_bytes(raiz))
    firma = doc.find("ds:Signature", NS)
    assert firma is not None and doc[-1] is firma
    si = firma.find("ds:SignedInfo", NS)

    def digest(el):
        return base64.b64encode(hashlib.sha1(etree.tostring(el, method="c14n")).digest()).decode()

    refs = si.findall("ds:Reference", NS)
    assert len(refs) == 3
    por_uri = {r.get("URI"): r.findtext("ds:DigestValue", namespaces=NS) for r in refs}

    sp = firma.find(".//etsi:SignedProperties", NS)
    ki = firma.find("ds:KeyInfo", NS)
    assert por_uri["#" + sp.get("Id")] == digest(sp)
    assert por_uri["#" + ki.get("Id")] == digest(ki)

    # Transformación enveloped: el comprobante sin la firma
    doc_sin_firma = etree.fromstring(xml_bytes(raiz))
    doc_sin_firma.remove(doc_sin_firma.find("ds:Signature", NS))
    assert por_uri["#comprobante"] == digest(doc_sin_firma)

    valor = base64.b64decode(firma.findtext("ds:SignatureValue", namespaces=NS))
    cert.public_key().verify(valor, etree.tostring(si, method="c14n"),
                             padding.PKCS1v15(), hashes.SHA1())


def test_firma_con_signxml(emisor, factura, llave_y_cert):
    """Verificación independiente de las referencias con la librería signxml."""
    from cryptography.hazmat.primitives import serialization
    from signxml import SignatureConfiguration, SignatureMethod, DigestAlgorithm, XMLVerifier

    llave, cert = llave_y_cert
    datos = xml_bytes(firmar_comprobante(_xml(emisor, factura), llave, cert))
    pem = cert.public_bytes(serialization.Encoding.PEM)
    config = SignatureConfiguration(
        signature_methods=frozenset({SignatureMethod.RSA_SHA1}),
        digest_algorithms=frozenset({DigestAlgorithm.SHA1}),
    )
    resultados = XMLVerifier().verify(datos, x509_cert=pem, expect_config=config,
                                      expect_references=3)
    assert len(resultados) == 3
