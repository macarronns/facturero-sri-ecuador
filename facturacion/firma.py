"""Firma XAdES-BES enveloped con RSA-SHA1 (ficha técnica SRI 2.34, sección 6).

Estructura según el ejemplo de firma que usa el SRI: tres referencias firmadas
(SignedProperties, KeyInfo y el comprobante), canonicalización C14N inclusiva.
"""
import base64
import hashlib
import os
import re
import secrets
import subprocess
import tempfile
from datetime import datetime, timezone

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography import x509
from cryptography.x509 import Certificate
from lxml import etree

DS = "http://www.w3.org/2000/09/xmldsig#"
ETSI = "http://uri.etsi.org/01903/v1.3.2#"
NSMAP = {"ds": DS, "etsi": ETSI}
C14N = "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"
RSA_SHA1 = "http://www.w3.org/2000/09/xmldsig#rsa-sha1"
SHA1 = "http://www.w3.org/2000/09/xmldsig#sha1"
ENVELOPED = "http://www.w3.org/2000/09/xmldsig#enveloped-signature"


def _ds(tag):
    return f"{{{DS}}}{tag}"


def _etsi(tag):
    return f"{{{ETSI}}}{tag}"


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _b64_lineas(data: bytes) -> str:
    texto = _b64(data)
    return "\n".join(texto[i:i + 76] for i in range(0, len(texto), 76))


def _sha1_c14n(el) -> str:
    return _b64(hashlib.sha1(etree.tostring(el, method="c14n")).digest())


def _int_b64(n: int) -> str:
    return _b64(n.to_bytes((n.bit_length() + 7) // 8, "big"))


def _nombre_emisor(cert: Certificate) -> str:
    return cert.issuer.rfc4514_string()


def _es_de_firma(cert: Certificate) -> bool:
    try:
        uso = cert.extensions.get_extension_for_class(x509.KeyUsage).value
    except x509.ExtensionNotFound:
        return True  # sin restricción de uso
    return uso.digital_signature or uso.content_commitment


def _misma_llave(llave, cert: Certificate) -> bool:
    return llave.public_key().public_numbers() == cert.public_key().public_numbers()


def _pares_con_openssl(contenido: bytes, clave: str):
    """Extrae TODAS las llaves y certificados con el comando openssl.

    Algunos .p12 (por ejemplo, los del Banco Central del Ecuador) traen dos pares:
    uno de cifrado y otro de firma. La librería cryptography solo devuelve el
    primero, así que aquí se leen todos. Nada se escribe en disco salvo un
    archivo temporal con el .p12 cifrado, que se borra al terminar.
    """
    with tempfile.NamedTemporaryFile(suffix=".p12", delete=False) as tmp:
        tmp.write(contenido)
        ruta = tmp.name
    entorno = dict(os.environ, FE_P12_PASS=clave)
    try:
        for extra in ([], ["-legacy"]):
            base = ["openssl", "pkcs12", "-in", ruta, "-passin", "env:FE_P12_PASS", *extra]
            llaves = subprocess.run(base + ["-nocerts", "-nodes"], capture_output=True, env=entorno)
            certs = subprocess.run(base + ["-nokeys"], capture_output=True, env=entorno)
            if llaves.returncode == 0 and certs.returncode == 0:
                break
        else:
            raise ValueError("No se pudo abrir el .p12 con openssl: "
                             + llaves.stderr.decode(errors="replace")[:300])
    finally:
        os.unlink(ruta)

    def bloques(texto: bytes, tipo: bytes):
        partes = re.findall(rb"-----BEGIN " + tipo + rb"-----.+?-----END " + tipo + rb"-----",
                            texto, re.S)
        return partes

    lista_llaves = [serialization.load_pem_private_key(b, None)
                    for t in (b"PRIVATE KEY", b"RSA PRIVATE KEY")
                    for b in bloques(llaves.stdout, t)]
    lista_certs = [x509.load_pem_x509_certificate(b) for b in bloques(certs.stdout, b"CERTIFICATE")]
    return lista_llaves, lista_certs


def elegir_par_de_firma(llaves, certs):
    for cert in certs:
        if not _es_de_firma(cert):
            continue
        for llave in llaves:
            if isinstance(llave, rsa.RSAPrivateKey) and _misma_llave(llave, cert):
                return llave, cert
    return None


def cargar_p12(contenido: bytes, clave: str):
    """Devuelve (clave privada, certificado) de FIRMA del archivo .p12.

    El SRI rechaza la firma (error 39) si se usa el certificado de cifrado.
    """
    llave, cert, otros = pkcs12.load_key_and_certificates(contenido, clave.encode())
    if llave is not None and cert is not None:
        par = elegir_par_de_firma([llave], [cert, *otros])
        if par:
            return par
    llaves, certs = _pares_con_openssl(contenido, clave)
    par = elegir_par_de_firma(llaves, certs)
    if par is None:
        raise ValueError("El .p12 no contiene un certificado RSA de firma digital con su llave")
    return par


def firmar_comprobante(raiz, llave: rsa.RSAPrivateKey, cert: Certificate, ahora=None):
    """Agrega ds:Signature al final de `raiz` (elemento con id="comprobante")."""
    if raiz.get("id") != "comprobante":
        raise ValueError('El elemento raíz debe tener id="comprobante"')
    n = str(secrets.randbelow(900000) + 100000)
    ids = {
        "firma": f"Signature{n}",
        "signed_info": f"Signature-SignedInfo{n}",
        "sp_ref": f"SignedPropertiesID{n}",
        "sp": f"Signature{n}-SignedProperties{n}",
        "cert": f"Certificate{n}",
        "ref": f"Reference-ID-{n}",
        "valor": f"SignatureValue{n}",
        "obj": f"Signature{n}-Object{n}",
    }
    ahora = ahora or datetime.now(timezone.utc).astimezone()

    # Digest del comprobante antes de insertar la firma (transformación enveloped)
    digest_comprobante = _sha1_c14n(raiz)
    cert_der = cert.public_bytes(serialization.Encoding.DER)
    pub = cert.public_key().public_numbers()

    firma = etree.SubElement(raiz, _ds("Signature"), nsmap=NSMAP, Id=ids["firma"])
    si = etree.SubElement(firma, _ds("SignedInfo"), Id=ids["signed_info"])
    etree.SubElement(si, _ds("CanonicalizationMethod"), Algorithm=C14N)
    etree.SubElement(si, _ds("SignatureMethod"), Algorithm=RSA_SHA1)

    def referencia(uri, digest_el=None, **attrs):
        ref = etree.SubElement(si, _ds("Reference"), **attrs, URI=uri)
        return ref

    ref_sp = referencia(f"#{ids['sp']}", Id=ids["sp_ref"],
                        Type="http://uri.etsi.org/01903#SignedProperties")
    ref_cert = referencia(f"#{ids['cert']}")
    ref_doc = referencia("#comprobante", Id=ids["ref"])
    transforms = etree.SubElement(ref_doc, _ds("Transforms"))
    etree.SubElement(transforms, _ds("Transform"), Algorithm=ENVELOPED)
    for ref in (ref_sp, ref_cert, ref_doc):
        insert_at = len(ref)
        dm = etree.Element(_ds("DigestMethod"), Algorithm=SHA1)
        ref.insert(insert_at, dm)
        etree.SubElement(ref, _ds("DigestValue"))

    valor = etree.SubElement(firma, _ds("SignatureValue"), Id=ids["valor"])

    ki = etree.SubElement(firma, _ds("KeyInfo"), Id=ids["cert"])
    x509 = etree.SubElement(ki, _ds("X509Data"))
    etree.SubElement(x509, _ds("X509Certificate")).text = _b64_lineas(cert_der)
    kv = etree.SubElement(ki, _ds("KeyValue"))
    rkv = etree.SubElement(kv, _ds("RSAKeyValue"))
    etree.SubElement(rkv, _ds("Modulus")).text = _int_b64(pub.n)
    etree.SubElement(rkv, _ds("Exponent")).text = _int_b64(pub.e)

    obj = etree.SubElement(firma, _ds("Object"), Id=ids["obj"])
    qp = etree.SubElement(obj, _etsi("QualifyingProperties"), Target=f"#{ids['firma']}")
    sp = etree.SubElement(qp, _etsi("SignedProperties"), Id=ids["sp"])
    ssp = etree.SubElement(sp, _etsi("SignedSignatureProperties"))
    etree.SubElement(ssp, _etsi("SigningTime")).text = ahora.isoformat(timespec="seconds")
    sc = etree.SubElement(ssp, _etsi("SigningCertificate"))
    c = etree.SubElement(sc, _etsi("Cert"))
    cd = etree.SubElement(c, _etsi("CertDigest"))
    etree.SubElement(cd, _ds("DigestMethod"), Algorithm=SHA1)
    etree.SubElement(cd, _ds("DigestValue")).text = _b64(hashlib.sha1(cert_der).digest())
    iser = etree.SubElement(c, _etsi("IssuerSerial"))
    etree.SubElement(iser, _ds("X509IssuerName")).text = _nombre_emisor(cert)
    etree.SubElement(iser, _ds("X509SerialNumber")).text = str(cert.serial_number)
    sdop = etree.SubElement(sp, _etsi("SignedDataObjectProperties"))
    dof = etree.SubElement(sdop, _etsi("DataObjectFormat"), ObjectReference=f"#{ids['ref']}")
    etree.SubElement(dof, _etsi("Description")).text = "contenido comprobante"
    etree.SubElement(dof, _etsi("MimeType")).text = "text/xml"

    # Digests en contexto (C14N inclusiva hereda los namespaces del documento)
    ref_sp.find(_ds("DigestValue")).text = _sha1_c14n(sp)
    ref_cert.find(_ds("DigestValue")).text = _sha1_c14n(ki)
    ref_doc.find(_ds("DigestValue")).text = digest_comprobante

    firma_bytes = llave.sign(
        etree.tostring(si, method="c14n"), padding.PKCS1v15(), hashes.SHA1()
    )
    valor.text = _b64_lineas(firma_bytes)
    return raiz


def xml_bytes(raiz) -> bytes:
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + etree.tostring(raiz, encoding="UTF-8")
