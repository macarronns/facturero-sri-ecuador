import base64
import email
from email import policy

import httpx
import pytest

from facturacion import correo as correo_mod
from facturacion.almacen import Almacen
from facturacion.correo import ConfigCorreo, correo_del_comprador
from facturacion.servicio import ServicioFacturacion
from facturacion.sri_cliente import ClienteSRI

from test_servicio_api import RECIBIDA

AUT = """<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body><ns2:autorizacionComprobanteResponse xmlns:ns2="http://ec.gob.sri.ws.autorizacion"><RespuestaAutorizacionComprobante><autorizaciones><autorizacion><estado>AUTORIZADO</estado><numeroAutorizacion>{clave}</numeroAutorizacion><fechaAutorizacion>2026-11-26T10:00:00-05:00</fechaAutorizacion><ambiente>PRUEBAS</ambiente><comprobante><![CDATA[{xml}]]></comprobante></autorizacion></autorizaciones></RespuestaAutorizacionComprobante></ns2:autorizacionComprobanteResponse></soap:Body></soap:Envelope>"""


class SMTPFalso:
    enviados = []

    def __init__(self, host, puerto, **kw):
        self.host, self.puerto = host, puerto

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, context=None):
        self.tls = True

    def login(self, usuario, clave):
        assert usuario == "yo@example.com" and clave == "app-pass"

    def send_message(self, msg):
        SMTPFalso.enviados.append(msg)


@pytest.fixture
def servicio(emisor, llave_y_cert, tmp_path, monkeypatch):
    SMTPFalso.enviados = []
    monkeypatch.setattr(correo_mod.smtplib, "SMTP", SMTPFalso)
    guardado = {}

    def manejar(request: httpx.Request):
        cuerpo = request.content.decode()
        if "Recepcion" in str(request.url):
            guardado["xml"] = base64.b64decode(cuerpo.split("<xml>")[1].split("</xml>")[0]).decode()
            return httpx.Response(200, content=RECIBIDA)
        clave = cuerpo.split("<claveAccesoComprobante>")[1].split("<")[0]
        xml = guardado["xml"].split("?>", 1)[1]
        return httpx.Response(200, content=AUT.format(clave=clave, xml=xml).encode())

    llave, cert = llave_y_cert
    cfg = ConfigCorreo(host="smtp.example.com", puerto=587, usuario="yo@example.com",
                       clave="app-pass", remitente="yo@example.com")
    return ServicioFacturacion(emisor, llave, cert, Almacen(str(tmp_path / "f.db")),
                               ClienteSRI("1", transporte=httpx.MockTransport(manejar)),
                               espera_autorizacion=0, correo=cfg)


def test_envia_xml_y_ride_al_autorizar(servicio, factura):
    r = servicio.emitir(factura)
    assert r["estado"] == "AUTORIZADO"
    assert r["correo"].startswith("ENVIADO")
    msg = email.message_from_bytes(SMTPFalso.enviados[0].as_bytes(), policy=policy.default)
    assert msg["To"] == "juan@example.com"
    assert "001-001-000000001" in msg["Subject"]
    adjuntos = {p.get_filename(): p.get_content() for p in msg.iter_attachments()}
    xml = adjuntos[f"{r['clave_acceso']}.xml"]
    assert b"<estado>AUTORIZADO</estado>" in xml and b"<![CDATA[" in xml
    assert adjuntos["RIDE-001-001-000000001.pdf"].startswith(b"%PDF")


def test_sin_correo_no_envia(servicio, factura):
    factura.comprador.email = None
    r = servicio.emitir(factura)
    assert r["estado"] == "AUTORIZADO" and r["correo"] == "SIN CORREO"
    assert SMTPFalso.enviados == []


def test_reenviar_a_otro_correo(servicio, factura):
    r = servicio.emitir(factura)
    servicio.enviar_correo(r["clave_acceso"], "otra@example.com")
    assert SMTPFalso.enviados[-1]["To"] == "otra@example.com"


def test_error_de_correo_no_deshace_la_autorizacion(servicio, factura, monkeypatch):
    def falla(*a, **k):
        raise OSError("sin red")
    monkeypatch.setattr(correo_mod, "enviar", falla)
    r = servicio.emitir(factura)
    assert r["estado"] == "AUTORIZADO" and r["correo"].startswith("ERROR")


def test_lee_correo_del_xml():
    xml = b'<factura><infoAdicional><campoAdicional nombre="Email">a@x.com; b@y.com</campoAdicional></infoAdicional></factura>'
    assert correo_del_comprador(xml) == "a@x.com, b@y.com"
    assert correo_del_comprador(b"<factura/>") is None
