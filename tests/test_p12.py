import datetime as dt

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID

from facturacion.firma import _pares_con_openssl, cargar_p12, elegir_par_de_firma


def _par(nombre, firma: bool):
    llave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    n = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, nombre)])
    ahora = dt.datetime.now(dt.timezone.utc)
    uso = x509.KeyUsage(digital_signature=firma, content_commitment=firma,
                        key_encipherment=not firma, data_encipherment=False,
                        key_agreement=False, key_cert_sign=False, crl_sign=False,
                        encipher_only=False, decipher_only=False)
    cert = (x509.CertificateBuilder().subject_name(n).issuer_name(n)
            .public_key(llave.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(ahora).not_valid_after(ahora + dt.timedelta(days=1))
            .add_extension(uso, critical=True).sign(llave, hashes.SHA256()))
    return llave, cert


def test_elige_el_certificado_de_firma_y_no_el_de_cifrado():
    # Como en los .p12 del Banco Central: primero el par de cifrado.
    l_cif, c_cif = _par("Encryption Certificate", firma=False)
    l_fir, c_fir = _par("Verification Certificate", firma=True)
    llave, cert = elegir_par_de_firma([l_cif, l_fir], [c_cif, c_fir])
    assert cert is c_fir and llave is l_fir


def test_p12_normal_de_firma():
    l, c = _par("Firma", firma=True)
    datos = pkcs12.serialize_key_and_certificates(
        b"f", l, c, None, serialization.BestAvailableEncryption(b"clave"))
    llave, cert = cargar_p12(datos, "clave")
    assert cert == c
    # La ruta con openssl también lee el mismo par
    llaves, certs = _pares_con_openssl(datos, "clave")
    assert certs == [c] and len(llaves) == 1


def test_p12_solo_de_cifrado_falla():
    l, c = _par("Cifrado", firma=False)
    datos = pkcs12.serialize_key_and_certificates(
        b"f", l, c, None, serialization.BestAvailableEncryption(b"clave"))
    with pytest.raises(ValueError, match="firma digital"):
        cargar_p12(datos, "clave")
