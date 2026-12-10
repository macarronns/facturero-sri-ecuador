import base64
import re
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient

from facturacion.app import crear_app
from facturacion.web.db import crear_motor, fabrica_sesiones
from facturacion.almacen import Almacen
from facturacion.servicio import ServicioFacturacion
from facturacion.sri_cliente import ClienteSRI

RECIBIDA = b"""<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body><ns2:validarComprobanteResponse xmlns:ns2="http://ec.gob.sri.ws.recepcion"><RespuestaRecepcionComprobante><estado>RECIBIDA</estado><comprobantes/></RespuestaRecepcionComprobante></ns2:validarComprobanteResponse></soap:Body></soap:Envelope>"""

DEVUELTA = b"""<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body><ns2:validarComprobanteResponse xmlns:ns2="http://ec.gob.sri.ws.recepcion"><RespuestaRecepcionComprobante><estado>DEVUELTA</estado><comprobantes><comprobante><claveAcceso>X</claveAcceso><mensajes><mensaje><identificador>35</identificador><mensaje>ARCHIVO NO CUMPLE ESTRUCTURA XML</mensaje><informacionAdicional>detalle</informacionAdicional><tipo>ERROR</tipo></mensaje></mensajes></comprobante></comprobantes></RespuestaRecepcionComprobante></ns2:validarComprobanteResponse></soap:Body></soap:Envelope>"""

AUTORIZADO = b"""<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body><ns2:autorizacionComprobanteResponse xmlns:ns2="http://ec.gob.sri.ws.autorizacion"><RespuestaAutorizacionComprobante><claveAccesoConsultada>X</claveAccesoConsultada><numeroComprobantes>1</numeroComprobantes><autorizaciones><autorizacion><estado>AUTORIZADO</estado><numeroAutorizacion>NUMAUT</numeroAutorizacion><fechaAutorizacion>2026-11-26T10:00:00-05:00</fechaAutorizacion><ambiente>PRUEBAS</ambiente><comprobante><![CDATA[<factura/>]]></comprobante><mensajes><mensaje><identificador>60</identificador><mensaje>ESTE PROCESO FUE REALIZADO EN EL AMBIENTE DE PRUEBAS</mensaje><tipo>ADVERTENCIA</tipo></mensaje></mensajes></autorizacion></autorizaciones></RespuestaAutorizacionComprobante></ns2:autorizacionComprobanteResponse></soap:Body></soap:Envelope>"""


def transporte(respuesta_recepcion, enviados):
    def manejar(request: httpx.Request):
        cuerpo = request.content.decode()
        enviados.append((str(request.url), cuerpo))
        if "Recepcion" in str(request.url):
            return httpx.Response(200, content=respuesta_recepcion)
        return httpx.Response(200, content=AUTORIZADO)
    return httpx.MockTransport(manejar)


@pytest.fixture
def armar(emisor, llave_y_cert, tmp_path):
    def _armar(respuesta=RECIBIDA):
        enviados = []
        llave, cert = llave_y_cert
        s = ServicioFacturacion(
            emisor, llave, cert, Almacen(str(tmp_path / "f.db")),
            ClienteSRI("1", transporte=transporte(respuesta, enviados)),
            ruc_proveedor=None, espera_autorizacion=0)
        return s, enviados
    return _armar


def test_emitir_autorizada(armar, factura):
    s, enviados = armar()
    r = s.emitir(factura)
    assert r["estado"] == "AUTORIZADO"
    assert r["numero"] == "001-001-000000001"
    assert r["numero_autorizacion"] == "NUMAUT"
    assert enviados[0][0].startswith("https://celcer.sri.gob.ec/")
    xml_enviado = enviados[0][1].split("<xml>")[1].split("</xml>")[0]
    assert base64.b64decode(xml_enviado).startswith(b'<?xml version="1.0" encoding="UTF-8"?>')
    assert r["clave_acceso"] in enviados[1][1]
    # El secuencial avanza
    assert s.emitir(factura)["numero"] == "001-001-000000002"


def test_devuelta_y_corregida_con_misma_clave(armar, factura, emisor, llave_y_cert, tmp_path):
    s, _ = armar(DEVUELTA)
    r = s.emitir(factura)
    assert r["estado"] == "DEVUELTA"
    assert r["mensajes"][0]["identificador"] == "35"
    s.cliente = ClienteSRI("1", transporte=transporte(RECIBIDA, []))
    r2 = s.corregir(r["clave_acceso"], factura)
    assert r2["estado"] == "AUTORIZADO" and r2["clave_acceso"] == r["clave_acceso"]


def test_sin_red_queda_pendiente(armar, factura):
    s, _ = armar()
    def caido(request):
        raise httpx.ConnectError("sin red")
    s.cliente = ClienteSRI("1", transporte=httpx.MockTransport(caido))
    r = s.emitir(factura)
    assert r["estado"] == "PENDIENTE_ENVIO"


def _app_con_usuario(s, tmp_path):
    from facturacion.web.db import Usuario
    from facturacion.web.seguridad import hash_clave
    sesiones = fabrica_sesiones(crear_motor(f"sqlite:///{tmp_path / 'web.db'}"))
    with sesiones() as db:
        db.add(Usuario(usuario="admin", nombre="Admin", clave_hash=hash_clave("clave-segura-1")))
        db.commit()
    return crear_app(servicio=s, sesiones=sesiones)


def test_api(armar, factura, tmp_path):
    s, _ = armar()
    with TestClient(_app_con_usuario(s, tmp_path)) as c:
        cuerpo = factura.model_dump(mode="json")
        # Sin sesión, la API no responde
        assert c.post("/api/facturas/calcular", json=cuerpo, follow_redirects=False).status_code in (303, 401)
        pagina = c.get("/entrar").text
        csrf = re.search(r'name="csrf" value="([^"]+)"', pagina).group(1)
        c.post("/entrar", data={"usuario": "admin", "clave": "clave-segura-1", "csrf": csrf})
        calc = c.post("/api/facturas/calcular", json=cuerpo).json()
        assert calc["importe_total"] == "28.50"
        r = c.post("/api/facturas", json=cuerpo)
        assert r.status_code == 200 and r.json()["estado"] == "AUTORIZADO"
        clave = r.json()["clave_acceso"]
        assert c.get(f"/api/facturas/{clave}").json()["estado"] == "AUTORIZADO"
        assert len(c.get("/api/facturas").json()) == 1
        mal = dict(cuerpo, pagos=[{"forma_pago": "01", "total": "1.00"}])
        assert c.post("/api/facturas", json=mal).status_code == 422
