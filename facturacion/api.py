"""API JSON del facturero (se publica en /api, requiere sesión iniciada)."""
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from .calculos import calcular
from .modelos import FacturaEntrada
from .ride import generar_ride
from .servicio import ServicioFacturacion

# Las rutas se publican bajo /api y exigen haber iniciado sesión (ver app.py).
router = APIRouter()


def servicio(request: Request) -> ServicioFacturacion:
    svc = request.app.state.servicio
    if svc is None:
        raise HTTPException(503, "La facturación no está disponible: "
                                 + (request.app.state.error_servicio or "revisa el .env"))
    return svc


@router.post("/facturas/calcular")
def calcular_factura(factura: FacturaEntrada):
    """Calcula totales sin numerar ni enviar nada."""
    t = calcular(factura)
    return {
        "subtotal": str(t.total_sin_impuestos), "descuento": str(t.total_descuento),
        "iva": [{"codigo_porcentaje": i.codigo_porcentaje, "base": str(i.base),
                 "valor": str(i.valor)} for i in t.impuestos],
        "propina": str(t.propina), "importe_total": str(t.importe_total),
        "errores": t.errores,
    }


@router.post("/facturas")
def emitir(factura: FacturaEntrada, s: ServicioFacturacion = Depends(servicio)):
    """Numera, genera, firma, envía al SRI y consulta la autorización."""
    try:
        return s.emitir(factura)
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.get("/facturas")
def listar(s: ServicioFacturacion = Depends(servicio)):
    return s.almacen.listar()


@router.get("/facturas/{clave}")
def obtener(clave: str, s: ServicioFacturacion = Depends(servicio)):
    if s.almacen.obtener(clave) is None:
        raise HTTPException(404, "Factura no encontrada")
    return s._resumen(clave)


@router.get("/facturas/{clave}/xml")
def descargar_xml(clave: str, s: ServicioFacturacion = Depends(servicio)):
    r = s.almacen.obtener(clave)
    if r is None:
        raise HTTPException(404, "Factura no encontrada")
    contenido = s.xml_autorizado_completo(clave) if r["estado"] == "AUTORIZADO" else r["xml_firmado"]
    return Response(contenido, media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="{clave}.xml"'})


@router.get("/facturas/{clave}/ride")
def descargar_ride(clave: str, s: ServicioFacturacion = Depends(servicio)):
    """RIDE en PDF. Si la factura no está autorizada, el PDF lo advierte en rojo."""
    r = s.almacen.obtener(clave)
    if r is None:
        raise HTTPException(404, "Factura no encontrada")
    pdf = generar_ride(r["xml_autorizado"] or r["xml_firmado"],
                       r["numero_autorizacion"], r["fecha_autorizacion"])
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="RIDE-{clave}.pdf"'})


@router.post("/facturas/{clave}/correo")
def reenviar_correo(clave: str, destinatario: str | None = None,
                    s: ServicioFacturacion = Depends(servicio)):
    """Envía (o reenvía) el XML y el RIDE al correo del comprador o al indicado."""
    try:
        return s.enviar_correo(clave, destinatario)
    except KeyError:
        raise HTTPException(404, "Factura no encontrada")
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@router.post("/facturas/{clave}/reintentar")
def reintentar(clave: str, s: ServicioFacturacion = Depends(servicio)):
    """Reenvía una factura pendiente o en proceso, con la misma clave."""
    try:
        return s.transmitir(clave)
    except KeyError:
        raise HTTPException(404, "Factura no encontrada")


@router.put("/facturas/{clave}")
def corregir(clave: str, factura: FacturaEntrada, s: ServicioFacturacion = Depends(servicio)):
    """Corrige una factura devuelta o no autorizada y la reenvía con la misma clave."""
    try:
        return s.corregir(clave, factura)
    except KeyError:
        raise HTTPException(404, "Factura no encontrada")
    except ValueError as exc:
        raise HTTPException(422, str(exc))
