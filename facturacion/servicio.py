"""Orquestación: validar, numerar, generar XML, firmar, enviar y autorizar."""
import json
import secrets
import time
from dataclasses import asdict

import httpx

from datetime import datetime

from lxml import etree

from . import correo as correo_mod
from .almacen import Almacen
from .calculos import calcular
from .clave_acceso import generar_clave_acceso
from .firma import firmar_comprobante, xml_bytes
from .modelos import Emisor, FacturaEntrada
from .ride import generar_ride
from .sri_cliente import ClienteSRI
from .xml_factura import construir_xml

# Códigos del SRI que indican que la clave ya fue recibida antes (reenvío).
CODIGOS_YA_RECIBIDA = {"43", "45", "70"}


class ServicioFacturacion:
    def __init__(self, emisor: Emisor, llave, certificado, almacen: Almacen,
                 cliente: ClienteSRI, ruc_proveedor: str | None = None,
                 espera_autorizacion: float = 3.0, intentos_autorizacion: int = 3,
                 correo: correo_mod.ConfigCorreo | None = None):
        self.emisor = emisor
        self.llave = llave
        self.cert = certificado
        self.almacen = almacen
        self.cliente = cliente
        self.ruc_proveedor = ruc_proveedor
        self.espera = espera_autorizacion
        self.intentos = intentos_autorizacion
        self.correo = correo

    def generar_firmado(self, factura: FacturaEntrada, clave: str | None = None,
                        secuencial: str | None = None) -> tuple[str, str, bytes, str]:
        totales = calcular(factura)
        if totales.errores:
            raise ValueError("; ".join(totales.errores))
        e = self.emisor
        if clave is None:
            secuencial = self.almacen.siguiente_secuencial(e.estab, e.pto_emi)
            clave = generar_clave_acceso(
                factura.fecha_emision, "01", e.ruc, e.ambiente, e.estab, e.pto_emi,
                secuencial, f"{secrets.randbelow(10**8):08d}",
            )
        raiz = construir_xml(e, factura, totales, clave, secuencial, self.ruc_proveedor)
        firmar_comprobante(raiz, self.llave, self.cert)
        return clave, secuencial, xml_bytes(raiz), str(totales.importe_total)

    def vista_previa(self, factura: FacturaEntrada) -> bytes:
        """PDF de cómo quedará la factura, sin numerar, firmar, guardar ni enviar."""

        totales = calcular(factura)
        if totales.errores:
            raise ValueError("; ".join(totales.errores))
        raiz = construir_xml(self.emisor, factura, totales, "0" * 49, "BORRADOR", self.ruc_proveedor)
        return generar_ride(xml_bytes(raiz), vista_previa=True)

    def emitir(self, factura: FacturaEntrada) -> dict:
        """Emite y transmite de inmediato (regla vigente desde el 1-ene-2026)."""
        clave, secuencial, xml, total = self.generar_firmado(factura)
        self.almacen.guardar(
            clave_acceso=clave, estab=self.emisor.estab, pto_emi=self.emisor.pto_emi,
            secuencial=secuencial, fecha_emision=factura.fecha_emision.isoformat(),
            identificacion_comprador=factura.comprador.identificacion,
            importe_total=total, estado="PENDIENTE_ENVIO", xml_firmado=xml,
        )
        return self.transmitir(clave)

    def corregir(self, clave: str, factura: FacturaEntrada) -> dict:
        """Regenera una factura DEVUELTA o NO AUTORIZADA con la misma clave y secuencial."""
        registro = self.almacen.obtener(clave)
        if registro is None:
            raise KeyError(clave)
        if registro["estado"] not in ("DEVUELTA", "NO AUTORIZADO", "PENDIENTE_ENVIO"):
            raise ValueError(f"No se puede corregir una factura en estado {registro['estado']}")
        if factura.fecha_emision.strftime("%d%m%Y") != clave[:8]:
            raise ValueError("La fecha de emisión debe coincidir con la de la clave de acceso")
        _, _, xml, total = self.generar_firmado(factura, clave, registro["secuencial"])
        self.almacen.actualizar(
            clave, xml_firmado=xml, importe_total=total, estado="PENDIENTE_ENVIO",
            identificacion_comprador=factura.comprador.identificacion, mensajes=[])
        return self.transmitir(clave)

    def transmitir(self, clave: str) -> dict:
        """Envía (o reenvía) una factura guardada y consulta su autorización."""
        registro = self.almacen.obtener(clave)
        if registro is None:
            raise KeyError(clave)
        if registro["estado"] == "AUTORIZADO":
            return self._resumen(clave)
        try:
            recepcion = self.cliente.enviar(registro["xml_firmado"])
        except httpx.HTTPError as exc:
            self.almacen.actualizar(clave, estado="PENDIENTE_ENVIO", mensajes=[
                {"identificador": "RED", "mensaje": f"No se pudo contactar al SRI: {exc}"}])
            return self._resumen(clave)

        ya_recibida = any(m.identificador in CODIGOS_YA_RECIBIDA for m in recepcion.mensajes)
        if recepcion.estado == "DEVUELTA" and not ya_recibida:
            self.almacen.actualizar(clave, estado="DEVUELTA",
                                    mensajes=[asdict(m) for m in recepcion.mensajes])
            return self._resumen(clave)

        self.almacen.actualizar(clave, estado="RECIBIDA",
                                mensajes=[asdict(m) for m in recepcion.mensajes])
        return self.consultar_autorizacion(clave)

    def consultar_autorizacion(self, clave: str) -> dict:
        for intento in range(self.intentos):
            if self.espera:
                time.sleep(self.espera)
            try:
                aut = self.cliente.autorizar(clave)
            except httpx.HTTPError:
                continue
            if aut.estado == "AUTORIZADO":
                self.almacen.actualizar(
                    clave, estado="AUTORIZADO", numero_autorizacion=aut.numero_autorizacion,
                    fecha_autorizacion=aut.fecha_autorizacion, xml_autorizado=aut.comprobante,
                    mensajes=[asdict(m) for m in aut.mensajes])
                if self.correo:
                    self.enviar_correo(clave)
                break
            if aut.estado == "NO AUTORIZADO":
                self.almacen.actualizar(clave, estado="NO AUTORIZADO",
                                        mensajes=[asdict(m) for m in aut.mensajes])
                break
        else:
            self.almacen.actualizar(clave, estado="EN PROCESO")
        return self._resumen(clave)

    def xml_autorizado_completo(self, clave: str) -> bytes:
        """XML con el formato de respuesta de autorización del SRI, para el cliente."""
        r = self.almacen.obtener(clave)
        comprobante = r["xml_autorizado"] or r["xml_firmado"]
        if isinstance(comprobante, bytes):
            comprobante = comprobante.decode("utf-8")
        aut = etree.Element("autorizacion")
        etree.SubElement(aut, "estado").text = r["estado"]
        etree.SubElement(aut, "numeroAutorizacion").text = r["numero_autorizacion"] or ""
        etree.SubElement(aut, "fechaAutorizacion").text = r["fecha_autorizacion"] or ""
        etree.SubElement(aut, "ambiente").text = (
            "PRUEBAS" if self.emisor.ambiente == "1" else "PRODUCCIÓN")
        etree.SubElement(aut, "comprobante").text = etree.CDATA(comprobante)
        return etree.tostring(aut, xml_declaration=True, encoding="UTF-8")

    def enviar_correo(self, clave: str, destinatario: str | None = None) -> dict:
        """Envía el XML y el RIDE al comprador. Solo para facturas autorizadas."""
        r = self.almacen.obtener(clave)
        if r is None:
            raise KeyError(clave)
        if r["estado"] != "AUTORIZADO":
            raise ValueError("Solo se envían por correo facturas autorizadas")
        if self.correo is None:
            raise ValueError("El correo no está configurado (FE_SMTP_* en el .env)")
        comprobante = r["xml_autorizado"] or r["xml_firmado"]
        para = destinatario or correo_mod.correo_del_comprador(comprobante)
        if not para:
            self.almacen.actualizar(clave, correo="SIN CORREO")
            return self._resumen(clave)
        numero = f"{r['estab']}-{r['pto_emi']}-{r['secuencial']}"
        pdf = generar_ride(comprobante, r["numero_autorizacion"], r["fecha_autorizacion"])
        msg = correo_mod.armar_mensaje(
            self.correo, para, self.emisor.razon_social, numero, clave,
            r["importe_total"], self.xml_autorizado_completo(clave), pdf)
        try:
            correo_mod.enviar(self.correo, msg)
            estado = f"ENVIADO {datetime.now().isoformat(timespec='seconds')}"
        except Exception as exc:  # el envío no debe deshacer la autorización
            estado = f"ERROR {type(exc).__name__}: {exc}"[:300]
        self.almacen.actualizar(clave, correo=estado)
        return self._resumen(clave)

    def _resumen(self, clave: str) -> dict:
        r = self.almacen.obtener(clave)
        return {
            "clave_acceso": r["clave_acceso"],
            "numero": f"{r['estab']}-{r['pto_emi']}-{r['secuencial']}",
            "estado": r["estado"],
            "importe_total": r["importe_total"],
            "numero_autorizacion": r["numero_autorizacion"],
            "fecha_autorizacion": r["fecha_autorizacion"],
            "mensajes": json.loads(r["mensajes"] or "[]"),
            "correo": r.get("correo"),
        }
