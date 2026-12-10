"""Cifras del panel: ingresos, egresos, ventas por mes, rankings y cuentas por cobrar.

Los montos de ingresos y egresos son SIN IVA (el IVA no es ganancia ni gasto tuyo:
se cobra o paga por cuenta del SRI). El IVA se muestra aparte.
Solo cuentan las facturas AUTORIZADAS por el SRI.
"""
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from functools import lru_cache

from sqlalchemy import extract, select
from sqlalchemy.orm import Session

from .. import catalogos
from ..lector_xml import FacturaXML, XMLNoValido, leer_factura
from .db import Cliente, Cobro, Compra
from .negocio import hoy_ecuador

CERO = Decimal("0")
MESES = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]
MESES_LARGOS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
                "septiembre", "octubre", "noviembre", "diciembre"]


@lru_cache(maxsize=8192)
def _leer(clave: str, xml: bytes) -> FacturaXML | None:
    # El XML firmado de una factura no cambia, así que se puede recordar.
    try:
        return leer_factura(xml)
    except XMLNoValido:
        return None


def _facturas(almacen, desde: str | None = None, hasta: str | None = None):
    for r in almacen.para_reportes(desde, hasta):
        xml = r["xml_firmado"]
        fx = _leer(r["clave_acceso"], bytes(xml) if not isinstance(xml, bytes) else xml)
        if fx is not None:
            yield r, fx


def _f(valor: Decimal) -> float:
    return float(round(valor, 2))


def anios_disponibles(db: Session, almacen) -> list[int]:
    anios = {hoy_ecuador().year}
    if almacen is not None:
        filas = almacen.con.execute("SELECT DISTINCT substr(fecha_emision, 1, 4) FROM facturas").fetchall()
        anios |= {int(f[0]) for f in filas if f[0] and f[0].isdigit()}
    anios |= {int(a) for (a,) in db.execute(select(extract("year", Compra.fecha)).distinct()) if a}
    return sorted(anios, reverse=True)


def por_cobrar(db: Session, almacen) -> list[dict]:
    """Facturas autorizadas con plazo de pago (a crédito) que aún no se marcan como cobradas."""
    if almacen is None:
        return []
    cobradas = set(db.scalars(select(Cobro.clave_acceso)))
    hoy = hoy_ecuador()
    lista = []
    for r, fx in _facturas(almacen):
        if r["estado"] != "AUTORIZADO" or not fx.plazo_dias or r["clave_acceso"] in cobradas:
            continue
        vence = fx.fecha + timedelta(days=fx.plazo_dias)
        lista.append({"clave_acceso": r["clave_acceso"], "numero": fx.numero, "fecha": fx.fecha.isoformat(),
                      "vence": vence.isoformat(), "dias_vencida": max((hoy - vence).days, 0),
                      "cliente_id": fx.comprador_id, "cliente": fx.comprador_nombre, "total": _f(fx.total)})
    lista.sort(key=lambda x: x["vence"])
    return lista


def datos_panel(db: Session, almacen, anio: int, mes: int | None = None) -> dict:
    """Todo lo que dibuja el panel para un año (y, si se elige, el detalle de un mes)."""
    meses = [{"mes": i + 1, "nombre": MESES[i], "ingresos": CERO, "egresos": CERO,
              "n_facturas": 0, "iva_cobrado": CERO, "iva_pagado": CERO} for i in range(12)]
    productos: dict[str, dict] = {}
    clientes: dict[str, dict] = {}
    pendientes_sri = 0

    if almacen is not None:
        for r, fx in _facturas(almacen, f"{anio}-01-01", f"{anio}-12-31"):
            if r["estado"] != "AUTORIZADO":
                if r["estado"] in ("EN PROCESO", "RECIBIDA", "PENDIENTE_ENVIO"):
                    pendientes_sri += 1
                continue
            m = meses[fx.fecha.month - 1]
            m["ingresos"] += fx.subtotal
            m["iva_cobrado"] += fx.iva
            m["n_facturas"] += 1
            if mes and fx.fecha.month != mes:
                continue
            c = clientes.setdefault(fx.comprador_id, {"nombre": fx.comprador_nombre, "monto": CERO, "facturas": 0})
            c["monto"] += fx.subtotal
            c["facturas"] += 1
            for l in fx.lineas:
                clave = l.codigo or l.descripcion
                p = productos.setdefault(clave, {"codigo": l.codigo, "nombre": l.descripcion,
                                                 "monto": CERO, "cantidad": CERO})
                p["nombre"] = l.descripcion or p["nombre"]
                p["monto"] += l.subtotal
                p["cantidad"] += l.cantidad

    categorias: dict[str, Decimal] = defaultdict(lambda: CERO)
    compras = db.scalars(select(Compra).where(extract("year", Compra.fecha) == anio)).all()
    for cp in compras:
        m = meses[cp.fecha.month - 1]
        m["egresos"] += cp.subtotal
        m["iva_pagado"] += cp.iva or CERO
        if not mes or cp.fecha.month == mes:
            categorias[cp.categoria] += cp.subtotal

    # Nombres de clientes según tu lista de clientes (más actual que el XML).
    if clientes:
        nombres = dict(db.execute(select(Cliente.identificacion, Cliente.razon_social)
                                  .where(Cliente.identificacion.in_(list(clientes)))).all())
        for ident, c in clientes.items():
            c["nombre"] = nombres.get(ident) or c["nombre"] or ident
    if catalogos.CONSUMIDOR_FINAL_ID in clientes:
        clientes[catalogos.CONSUMIDOR_FINAL_ID]["nombre"] = "CONSUMIDOR FINAL"

    hasta_mes = 12
    hoy = hoy_ecuador()
    if anio == hoy.year:
        hasta_mes = hoy.month
    serie = []
    for m in meses:
        serie.append({"mes": m["mes"], "nombre": m["nombre"], "ingresos": _f(m["ingresos"]),
                      "egresos": _f(m["egresos"]), "resultado": _f(m["ingresos"] - m["egresos"]),
                      "n_facturas": m["n_facturas"],
                      "ticket": _f(m["ingresos"] / m["n_facturas"]) if m["n_facturas"] else 0,
                      "iva_cobrado": _f(m["iva_cobrado"]), "iva_pagado": _f(m["iva_pagado"]),
                      "futuro": anio > hoy.year or (anio == hoy.year and m["mes"] > hasta_mes)})

    elegidos = [m for m in meses if not mes or m["mes"] == mes]
    ingresos = sum((m["ingresos"] for m in elegidos), CERO)
    egresos = sum((m["egresos"] for m in elegidos), CERO)
    cobrar = por_cobrar(db, almacen)

    def top(dic: dict, n: int = 10) -> list[dict]:
        orden = sorted(dic.values(), key=lambda x: x["monto"], reverse=True)
        principales = orden[:n]
        resto = orden[n:]
        salida = [{**x, "monto": _f(x["monto"]),
                   **({"cantidad": float(x["cantidad"])} if "cantidad" in x else {})} for x in principales]
        if resto:
            salida.append({"nombre": f"Otros ({len(resto)})", "otros": True,
                           "monto": _f(sum((x["monto"] for x in resto), CERO))})
        return salida

    return {
        "anio": anio, "mes": mes,
        "periodo": f"{MESES_LARGOS[mes - 1]} {anio}" if mes else str(anio),
        "meses": serie,
        "kpis": {
            "ingresos": _f(ingresos), "egresos": _f(egresos), "resultado": _f(ingresos - egresos),
            "n_facturas": sum(m["n_facturas"] for m in elegidos),
            "iva_cobrado": _f(sum((m["iva_cobrado"] for m in elegidos), CERO)),
            "iva_pagado": _f(sum((m["iva_pagado"] for m in elegidos), CERO)),
            "por_cobrar": _f(sum((Decimal(str(x["total"])) for x in cobrar), CERO)),
            "n_por_cobrar": len(cobrar),
            "vencidas": sum(1 for x in cobrar if x["dias_vencida"] > 0),
            "pendientes_sri": pendientes_sri,
        },
        "productos": top(productos),
        "clientes": top(clientes),
        "categorias": [{"nombre": k, "monto": _f(v)} for k, v in
                       sorted(categorias.items(), key=lambda kv: kv[1], reverse=True)],
        "por_cobrar": cobrar[:200],
    }

