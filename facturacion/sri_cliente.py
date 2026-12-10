"""Cliente de los servicios web offline del SRI (recepción y autorización)."""
import base64
from dataclasses import dataclass, field

import httpx
from lxml import etree

URLS = {
    "1": {  # pruebas
        "recepcion": "https://celcer.sri.gob.ec/comprobantes-electronicos-ws/RecepcionComprobantesOffline",
        "autorizacion": "https://celcer.sri.gob.ec/comprobantes-electronicos-ws/AutorizacionComprobantesOffline",
    },
    "2": {  # producción
        "recepcion": "https://cel.sri.gob.ec/comprobantes-electronicos-ws/RecepcionComprobantesOffline",
        "autorizacion": "https://cel.sri.gob.ec/comprobantes-electronicos-ws/AutorizacionComprobantesOffline",
    },
}

SOBRE_RECEPCION = """<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" xmlns:ec="http://ec.gob.sri.ws.recepcion"><soapenv:Header/><soapenv:Body><ec:validarComprobante><xml>{xml}</xml></ec:validarComprobante></soapenv:Body></soapenv:Envelope>"""

SOBRE_AUTORIZACION = """<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" xmlns:ec="http://ec.gob.sri.ws.autorizacion"><soapenv:Header/><soapenv:Body><ec:autorizacionComprobante><claveAccesoComprobante>{clave}</claveAccesoComprobante></ec:autorizacionComprobante></soapenv:Body></soapenv:Envelope>"""


@dataclass
class Mensaje:
    identificador: str
    mensaje: str
    informacion_adicional: str = ""
    tipo: str = ""


@dataclass
class RespuestaRecepcion:
    estado: str  # RECIBIDA o DEVUELTA
    mensajes: list[Mensaje] = field(default_factory=list)


@dataclass
class RespuestaAutorizacion:
    estado: str  # AUTORIZADO, NO AUTORIZADO, EN PROCESO o SIN RESPUESTA
    numero_autorizacion: str = ""
    fecha_autorizacion: str = ""
    comprobante: str = ""
    mensajes: list[Mensaje] = field(default_factory=list)


def _local(el):
    return etree.QName(el).localname


def _buscar(raiz, nombre):
    return [e for e in raiz.iter() if isinstance(e.tag, str) and _local(e) == nombre]


def _texto(el, nombre):
    for hijo in el:
        if isinstance(hijo.tag, str) and _local(hijo) == nombre:
            return (hijo.text or "").strip()
    return ""


def _mensajes(el) -> list[Mensaje]:
    return [
        Mensaje(
            identificador=_texto(m, "identificador"),
            mensaje=_texto(m, "mensaje"),
            informacion_adicional=_texto(m, "informacionAdicional"),
            tipo=_texto(m, "tipo"),
        )
        for m in _buscar(el, "mensaje")
        if _texto(m, "identificador")
    ]


def parsear_recepcion(contenido: bytes) -> RespuestaRecepcion:
    raiz = etree.fromstring(contenido)
    resp = _buscar(raiz, "RespuestaRecepcionComprobante")
    if not resp:
        raise ValueError("Respuesta de recepción sin RespuestaRecepcionComprobante")
    return RespuestaRecepcion(estado=_texto(resp[0], "estado"), mensajes=_mensajes(resp[0]))


def parsear_autorizacion(contenido: bytes) -> RespuestaAutorizacion:
    raiz = etree.fromstring(contenido)
    autorizaciones = _buscar(raiz, "autorizacion")
    if not autorizaciones:
        return RespuestaAutorizacion(estado="SIN RESPUESTA")
    # Si hay varias respuestas, el SRI devuelve primero la más reciente.
    a = autorizaciones[0]
    return RespuestaAutorizacion(
        estado=_texto(a, "estado"),
        numero_autorizacion=_texto(a, "numeroAutorizacion"),
        fecha_autorizacion=_texto(a, "fechaAutorizacion"),
        comprobante=_texto(a, "comprobante"),
        mensajes=_mensajes(a),
    )


class ClienteSRI:
    def __init__(self, ambiente: str, timeout: float = 30.0, transporte=None):
        if ambiente not in URLS:
            raise ValueError("Ambiente debe ser '1' (pruebas) o '2' (producción)")
        self.urls = URLS[ambiente]
        self.http = httpx.Client(timeout=timeout, transport=transporte)

    def _post(self, url: str, sobre: str) -> bytes:
        r = self.http.post(
            url,
            content=sobre.encode("utf-8"),
            headers={"Content-Type": "text/xml; charset=utf-8", "SOAPAction": ""},
        )
        r.raise_for_status()
        return r.content

    def enviar(self, xml_firmado: bytes) -> RespuestaRecepcion:
        if len(xml_firmado) > 320 * 1024:
            raise ValueError("El comprobante supera 320 KB, máximo del SRI")
        sobre = SOBRE_RECEPCION.format(xml=base64.b64encode(xml_firmado).decode())
        return parsear_recepcion(self._post(self.urls["recepcion"], sobre))

    def autorizar(self, clave_acceso: str) -> RespuestaAutorizacion:
        sobre = SOBRE_AUTORIZACION.format(clave=clave_acceso)
        return parsear_autorizacion(self._post(self.urls["autorizacion"], sobre))
