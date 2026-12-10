import os

# Antes de importar la app: clave de sesión fija y sin leer el .env real.
os.environ.setdefault("FE_SECRET_KEY", "clave-solo-para-pruebas")
os.environ["FE_ENV"] = os.path.join(os.path.dirname(__file__), "no-existe.env")

import datetime as dt
from decimal import Decimal

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from facturacion.modelos import Comprador, Emisor, FacturaEntrada, Item, Pago


@pytest.fixture(scope="session")
def llave_y_cert():
    """Certificado autofirmado solo para pruebas (no sirve ante el SRI)."""
    llave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nombre = x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, "EC"),
        x509.NameAttribute(NameOID.COMMON_NAME, "PRUEBA FIRMA"),
    ])
    ahora = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder().subject_name(nombre).issuer_name(nombre)
        .public_key(llave.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(ahora - dt.timedelta(days=1))
        .not_valid_after(ahora + dt.timedelta(days=30))
        .sign(llave, hashes.SHA256())
    )
    return llave, cert


@pytest.fixture
def emisor():
    return Emisor(
        ruc="1790012345001", razon_social="EMPRESA DE PRUEBA S.A.",
        nombre_comercial="Prueba", direccion_matriz="Av. Amazonas N1-23, Quito",
        estab="001", pto_emi="001", obligado_contabilidad=True,
    )


@pytest.fixture
def factura():
    return FacturaEntrada(
        fecha_emision=dt.date(2026, 11, 26),
        comprador=Comprador(tipo_identificacion="05", identificacion="1710034065",
                            razon_social="JUAN PEREZ", email="juan@example.com"),
        items=[
            Item(codigo_principal="P001", descripcion="Servicio contable",
                 cantidad=Decimal("2"), precio_unitario=Decimal("10.00"),
                 codigo_iva="4"),
            Item(codigo_principal="P002", descripcion="Libro",
                 cantidad=Decimal("1"), precio_unitario=Decimal("5.50"),
                 codigo_iva="0"),
        ],
        pagos=[Pago(forma_pago="01", total=Decimal("28.50"))],
    )
