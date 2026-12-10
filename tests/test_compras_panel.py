"""Compras y gastos (XML del SRI y manuales), cobros y panel de gráficos."""
import datetime as dt
import io
import zipfile
from decimal import Decimal

import pytest
from lxml import etree

from facturacion.calculos import calcular
from facturacion.clave_acceso import generar_clave_acceso
from facturacion.lector_xml import XMLNoValido, leer_factura
from facturacion.modelos import Comprador, Emisor, FacturaEntrada, Item, Pago
from facturacion.web.db import Compra
from facturacion.xml_factura import construir_xml

from test_web import crear_cliente, crear_producto, csrf, lineas, producto, web, entorno  # noqa: F401

MI_RUC = "1790012345001"  # el emisor de las pruebas (conftest)
PROVEEDOR = Emisor(ruc="0992345678001", razon_social="DISTRIBUIDORA PROVEEDORA S.A.",
                   direccion_matriz="Guayaquil", estab="002", pto_emi="010")


def xml_proveedor(secuencial="000000123", comprador_id=MI_RUC, fecha=None, envuelto=True,
                  emisor=PROVEEDOR, plazo=None):
    fecha = fecha or dt.date.today()
    f = FacturaEntrada(
        fecha_emision=fecha,
        comprador=Comprador(tipo_identificacion="04", identificacion=comprador_id, razon_social="EMPRESA DE PRUEBA S.A."),
        items=[Item(codigo_principal="ARR", descripcion="Arroz quintal", cantidad=Decimal("2"),
                    precio_unitario=Decimal("40"), codigo_iva="0"),
               Item(codigo_principal="ACE", descripcion="Aceite caja", cantidad=Decimal("1"),
                    precio_unitario=Decimal("20"), codigo_iva="4")],
        pagos=[Pago(forma_pago="20", total=Decimal("103.00"), plazo=plazo,
                    unidad_tiempo="dias" if plazo else None)])
    t = calcular(f)
    clave = generar_clave_acceso(fecha, "01", emisor.ruc, "2", emisor.estab, emisor.pto_emi,
                                 secuencial, "12345678")
    xml = etree.tostring(construir_xml(emisor, f, t, clave, secuencial), encoding="unicode")
    if not envuelto:
        return xml.encode(), clave
    return (f"""<?xml version="1.0" encoding="UTF-8"?>
<autorizacion><estado>AUTORIZADO</estado><numeroAutorizacion>{clave}</numeroAutorizacion>
<fechaAutorizacion>2026-11-30T10:00:00-05:00</fechaAutorizacion><ambiente>PRODUCCIÓN</ambiente>
<comprobante><![CDATA[<?xml version="1.0" encoding="UTF-8"?>{xml}]]></comprobante></autorizacion>""").encode(), clave


# --- lector XML --------------------------------------------------------------

def test_lee_xml_envuelto_y_directo():
    for envuelto in (True, False):
        contenido, clave = xml_proveedor(envuelto=envuelto, plazo=30)
        fx = leer_factura(contenido)
        assert fx.clave_acceso == clave and fx.numero == "002-010-000000123"
        assert fx.emisor_ruc == "0992345678001" and fx.comprador_id == MI_RUC
        assert (fx.subtotal_0, fx.subtotal_iva, fx.iva, fx.total) == (
            Decimal("80.00"), Decimal("20.00"), Decimal("3.00"), Decimal("103.00"))
        assert fx.plazo_dias == 30 and len(fx.lineas) == 2
        assert (fx.numero_autorizacion == clave) is envuelto


def test_rechaza_lo_que_no_es_factura():
    with pytest.raises(XMLNoValido, match="nota de crédito"):
        leer_factura(b"<autorizacion><estado>AUTORIZADO</estado><comprobante><![CDATA[<notaCredito/>]]></comprobante></autorizacion>")
    with pytest.raises(XMLNoValido, match="no está autorizado"):
        leer_factura(b"<autorizacion><estado>NO AUTORIZADO</estado><comprobante><![CDATA[<factura/>]]></comprobante></autorizacion>")
    with pytest.raises(XMLNoValido, match="XML válido"):
        leer_factura(b"esto no es xml")
    # Sin entidades externas (XXE)
    with pytest.raises(XMLNoValido):
        leer_factura(b'<!DOCTYPE f [<!ENTITY x SYSTEM "file:///etc/passwd">]><factura>&x;</factura>')


# --- compras -----------------------------------------------------------------

def test_importar_compras_xml(web):
    c, _, sesiones = web
    bueno, clave = xml_proveedor()
    ajeno, _ = xml_proveedor("000000124", comprador_id="1710034065001")
    propio, _ = xml_proveedor("000000001", emisor=Emisor(ruc=MI_RUC, razon_social="YO", direccion_matriz="x",
                                                        estab="001", pto_emi="001"))
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w") as z:
        z.writestr("carpeta/repetida.xml", bueno)
    archivos = [("archivos", ("a.xml", bueno, "text/xml")), ("archivos", ("b.xml", ajeno, "text/xml")),
                ("archivos", ("c.xml", propio, "text/xml")), ("archivos", ("d.zip", zip_buf.getvalue(), "application/zip")),
                ("archivos", ("e.xml", b"<roto", "text/xml"))]
    r = c.post("/compras/importar", data={"csrf": csrf(c, "/compras/importar"), "accion": "revisar"}, files=archivos)
    assert r.status_code == 200
    assert "DISTRIBUIDORA PROVEEDORA" in r.text
    assert "no de tu RUC" in r.text           # b: a nombre de otra persona
    assert "tú emitiste" in r.text            # c: es una venta propia
    assert "Repetida" in r.text               # d: la misma de a, dentro del zip
    assert "XML válido" in r.text             # e
    assert "<b>2</b> de 5" in r.text          # a y b se pueden registrar

    # Se registra solo la marcada (índice 0) con la categoría elegida
    import re
    nombres = re.findall(r'name="nombre" value="([^"]*)"', r.text)
    contenidos = re.findall(r'name="contenido" value="([^"]*)"', r.text)
    r = c.post("/compras/importar", data={"csrf": csrf(c, "/compras/importar"), "accion": "importar",
                                          "nombre": nombres, "contenido": contenidos, "incluir": ["0"],
                                          "categoria_0": "Mercadería e inventario"})
    assert "Se registraron 1 compra" in r.text and "DISTRIBUIDORA PROVEEDORA" in r.text
    with sesiones() as db:
        cp = db.query(Compra).one()
        assert (cp.clave_acceso, cp.subtotal, cp.iva, cp.total, cp.origen) == (
            clave, Decimal("100.00"), Decimal("3.00"), Decimal("103.00"), "xml")
        cid = cp.id

    # Volver a subirla: ya estaba registrada
    r = c.post("/compras/importar", data={"csrf": csrf(c, "/compras/importar")},
               files=[("archivos", ("a.xml", bueno, "text/xml"))])
    assert "Ya estaba registrada" in r.text and "Registrar las marcadas" not in r.text

    # De una compra XML solo cambia la categoría: los valores no se tocan
    r = c.post("/compras", data={"csrf": csrf(c, f"/compras/{cid}"), "id": str(cid), "categoria": "Arriendo",
                                 "subtotal_0": "999", "descripcion": "nota"})
    with sesiones() as db:
        cp = db.get(Compra, cid)
        assert cp.categoria == "Arriendo" and cp.total == Decimal("103.00")

    # La próxima factura de ese proveedor sugiere la última categoría usada
    otra, _ = xml_proveedor("000000200")
    r = c.post("/compras/importar", data={"csrf": csrf(c, "/compras/importar")},
               files=[("archivos", ("x.xml", otra, "text/xml"))])
    assert re.search(r"<option selected>Arriendo</option>", r.text)


def test_gasto_manual_y_eliminar(web):
    c, _, sesiones = web
    hoy = dt.date.today().isoformat()
    base = {"fecha": hoy, "proveedor_nombre": "luz eléctrica", "categoria": "Servicios básicos (luz, agua, internet, teléfono)",
            "subtotal_iva": "40", "tarifa": "15", "subtotal_0": "", "iva": ""}
    assert c.post("/compras", data={**base, "categoria": "", "csrf": csrf(c, "/compras/nueva")}).status_code == 422
    assert c.post("/compras", data={**base, "subtotal_iva": "", "csrf": csrf(c, "/compras/nueva")}).status_code == 422
    manana = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    assert c.post("/compras", data={**base, "fecha": manana, "csrf": csrf(c, "/compras/nueva")}).status_code == 422
    r = c.post("/compras", data={**base, "csrf": csrf(c, "/compras/nueva")})
    assert r.status_code == 200 and "46.00" in r.text
    r = c.post("/compras", data={**base, "proveedor_nombre": "Sueldo Juan", "categoria": "Sueldos y beneficios",
                                 "subtotal_iva": "", "subtotal_0": "482", "csrf": csrf(c, "/compras/nueva")})
    with sesiones() as db:
        gastos = {g.proveedor_nombre: g for g in db.query(Compra)}
        assert gastos["LUZ ELÉCTRICA"].iva == Decimal("6.00") and gastos["LUZ ELÉCTRICA"].total == Decimal("46.00")
        assert gastos["SUELDO JUAN"].iva == 0 and gastos["SUELDO JUAN"].total == Decimal("482.00")
        gid = gastos["SUELDO JUAN"].id
    assert "SUELDO JUAN" in c.get("/compras?categoria=Sueldos y beneficios").text
    assert "LUZ" not in c.get("/compras?categoria=Sueldos y beneficios").text
    c.post(f"/compras/{gid}/eliminar", data={"csrf": csrf(c, "/compras")})
    with sesiones() as db:
        assert db.query(Compra).count() == 1


# --- panel -------------------------------------------------------------------

def test_panel_ingresos_egresos_rankings_y_cobros(web):
    c, svc, sesiones = web
    crear_cliente(c)
    crear_producto(c, "P1", stock="10")
    crear_producto(c, "S1", precio="5.50", iva="0", controla=False)
    p1, s1 = producto(sesiones, "P1"), producto(sesiones, "S1")
    with sesiones() as db:
        from facturacion.web.db import Cliente
        cid = db.query(Cliente).one().id
    # Factura a crédito (30 días) al cliente: 2 x 10 + IVA 15 % + 1 x 5.50
    c.post("/facturar", data={"cliente_id": str(cid), "forma_pago": "20", "plazo": "30",
                              "csrf": csrf(c, "/facturar"), **lineas((p1.id, "2"), (s1.id, "1"))})
    # Consumidor final, de contado
    c.post("/facturar", data={"cliente_id": "", "forma_pago": "01", "csrf": csrf(c, "/facturar"),
                              **lineas((s1.id, "2"))})
    bueno, _ = xml_proveedor()
    r = c.post("/compras/importar", data={"csrf": csrf(c, "/compras/importar")},
               files=[("archivos", ("a.xml", bueno, "text/xml"))])
    import re
    c.post("/compras/importar", data={"csrf": csrf(c, "/compras/importar"), "accion": "importar",
                                      "nombre": re.findall(r'name="nombre" value="([^"]*)"', r.text),
                                      "contenido": re.findall(r'name="contenido" value="([^"]*)"', r.text),
                                      "incluir": ["0"], "categoria_0": "Mercadería e inventario"})

    hoy = dt.date.today()
    d = c.get(f"/panel/datos?anio={hoy.year}").json()
    mes = d["meses"][hoy.month - 1]
    assert mes["ingresos"] == 36.5 and mes["n_facturas"] == 2 and mes["egresos"] == 100.0
    assert mes["iva_cobrado"] == 3.0 and mes["iva_pagado"] == 3.0
    assert d["kpis"]["resultado"] == -63.5
    assert d["productos"][0]["codigo"] == "P1" and d["productos"][0]["monto"] == 20.0
    assert d["productos"][1]["cantidad"] == 3.0  # S1: 1 + 2
    assert d["clientes"][0]["nombre"] == "JUAN PEREZ"
    assert {x["nombre"] for x in d["clientes"]} == {"JUAN PEREZ", "CONSUMIDOR FINAL"}
    assert d["categorias"] == [{"nombre": "Mercadería e inventario", "monto": 100.0}]
    assert d["kpis"]["n_por_cobrar"] == 1 and d["kpis"]["por_cobrar"] == 28.5
    otro_mes = 1 if hoy.month != 1 else 2
    vacio = c.get(f"/panel/datos?anio={hoy.year}&mes={otro_mes}").json()
    assert vacio["productos"] == [] and vacio["kpis"]["ingresos"] == 0 and vacio["mes"] == otro_mes

    pagina = c.get("/panel")
    assert pagina.status_code == 200 and "chart.umd.min.js" in pagina.text and "Productos más vendidos" in pagina.text
    assert c.get("/estaticos/chart.umd.min.js").status_code == 200

    # Marcar como cobrada saca la factura de "por cobrar"; deshacer la devuelve
    clave = d["por_cobrar"][0]["clave_acceso"]
    assert "Marcar como cobrada" in c.get(f"/facturas/{clave}").text
    c.post(f"/facturas/{clave}/cobro", data={"csrf": csrf(c, "/panel"), "cobrada": "1"})
    assert c.get(f"/panel/datos?anio={hoy.year}").json()["kpis"]["n_por_cobrar"] == 0
    assert "Cobrada el" in c.get(f"/facturas/{clave}").text
    c.post(f"/facturas/{clave}/cobro", data={"csrf": csrf(c, "/panel"), "cobrada": "0"})
    assert c.get(f"/panel/datos?anio={hoy.year}").json()["kpis"]["n_por_cobrar"] == 1


def test_panel_sin_facturacion_configurada(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from facturacion.app import crear_app
    from facturacion.web.db import crear_motor, fabrica_sesiones
    monkeypatch.setenv("FE_EMISOR_JSON", str(tmp_path / "no-existe.json"))
    sesiones = fabrica_sesiones(crear_motor(f"sqlite:///{tmp_path / 'w.db'}"))
    with TestClient(crear_app(sesiones=sesiones)) as c:
        c.post("/configuracion-inicial", data={"nombre": "A B", "usuario": "a", "clave": "clave-segura-1",
                                               "clave2": "clave-segura-1", "csrf": csrf(c, "/configuracion-inicial")})
        r = c.get("/panel")
        assert r.status_code == 200 and "solo se ven las compras" in r.text
        assert c.get("/compras").status_code == 200
