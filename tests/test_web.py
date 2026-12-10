"""Pantallas web: sesión, CSRF, clientes, productos, inventario y facturar (SRI simulado)."""
import re
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from facturacion.almacen import Almacen
from facturacion.app import crear_app
from facturacion.servicio import ServicioFacturacion
from facturacion.sri_cliente import ClienteSRI
from facturacion.web.db import Cliente, MovimientoStock, Producto, crear_motor, fabrica_sesiones

from test_servicio_api import DEVUELTA, RECIBIDA, transporte

CLAVE = "clave-segura-1"


def csrf(c, url="/entrar"):
    return re.search(r'name="csrf" value="([^"]+)"', c.get(url).text).group(1)


@pytest.fixture
def entorno(emisor, llave_y_cert, tmp_path):
    llave, cert = llave_y_cert
    svc = ServicioFacturacion(emisor, llave, cert, Almacen(str(tmp_path / "f.db")),
                              ClienteSRI("1", transporte=transporte(RECIBIDA, [])),
                              ruc_proveedor=None, espera_autorizacion=0)
    sesiones = fabrica_sesiones(crear_motor(f"sqlite:///{tmp_path / 'web.db'}"))
    with TestClient(crear_app(servicio=svc, sesiones=sesiones)) as c:
        yield c, svc, sesiones


@pytest.fixture
def web(entorno):
    c, svc, sesiones = entorno
    r = c.post("/configuracion-inicial", data={"nombre": "Usuario Prueba", "usuario": "Maria",
                                               "clave": CLAVE, "clave2": CLAVE,
                                               "csrf": csrf(c, "/configuracion-inicial")})
    assert r.status_code == 200 and "Hola, Usuario" in r.text
    return c, svc, sesiones


def test_pide_sesion_y_configuracion_inicial(entorno):
    c, _, _ = entorno
    r = c.get("/clientes", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/entrar"
    assert "/configuracion-inicial" in c.get("/entrar", follow_redirects=False).headers.get("location", "/configuracion-inicial")


def test_clave_corta_rechazada(entorno):
    c, _, _ = entorno
    r = c.post("/configuracion-inicial", data={"nombre": "A", "usuario": "a", "clave": "corta",
                                               "clave2": "corta", "csrf": csrf(c, "/configuracion-inicial")})
    assert r.status_code == 422 and "10 caracteres" in r.text


def test_login_logout_y_csrf(web):
    c, _, _ = web
    assert c.post("/salir", data={"csrf": "malo"}).status_code == 400
    c.post("/salir", data={"csrf": csrf(c, "/")})
    assert c.get("/", follow_redirects=False).status_code == 303
    r = c.post("/entrar", data={"usuario": "maria", "clave": "equivocada", "csrf": csrf(c)})
    assert r.status_code == 401
    r = c.post("/entrar", data={"usuario": "MARIA", "clave": CLAVE, "csrf": csrf(c)})
    assert "Hola, Usuario" in r.text
    # Una segunda configuración inicial ya no es posible
    assert c.get("/configuracion-inicial", follow_redirects=False).status_code == 303


def crear_cliente(c, **extra):
    datos = {"tipo_identificacion": "05", "identificacion": "1710034065",
             "razon_social": "juan perez", "email": "juan@example.com", "csrf": csrf(c, "/clientes/nuevo")}
    datos.update(extra)
    return c.post("/clientes", data=datos)


def test_clientes(web):
    c, _, sesiones = web
    assert crear_cliente(c, identificacion="1710034066").status_code == 422  # cédula inválida
    r = crear_cliente(c)
    assert r.status_code == 200 and "JUAN PEREZ" in r.text
    assert crear_cliente(c).status_code == 422  # duplicado
    assert "JUAN PEREZ" in c.get("/clientes?q=1710").text
    with sesiones() as db:
        cli = db.query(Cliente).one()
        # Solo los datos del SRI + correo: no hay campos de teléfono, fecha de nacimiento, etc.
        assert set(Cliente.__table__.columns.keys()) <= {
            "id", "tipo_identificacion", "identificacion", "razon_social", "direccion", "email",
            "activo", "creado", "actualizado"}
    r = c.post(f"/clientes/{cli.id}/archivar", data={"csrf": csrf(c, "/clientes")})
    assert "JUAN PEREZ" not in c.get("/clientes").text


def crear_producto(c, codigo="P1", stock="3", precio="10.00", iva="4", controla=True):
    datos = {"codigo": codigo, "descripcion": f"Producto {codigo}", "precio": precio,
             "codigo_iva": iva, "stock_inicial": stock, "csrf": csrf(c, "/productos/nuevo")}
    if controla:
        datos["controla_stock"] = "1"
    return c.post("/productos", data=datos)


def producto(sesiones, codigo):
    with sesiones() as db:
        return db.query(Producto).filter_by(codigo=codigo).one()


def test_productos_e_inventario_nunca_negativo(web):
    c, _, sesiones = web
    assert crear_producto(c, iva="2").status_code == 422  # 12% derogado
    assert crear_producto(c, stock="-1").status_code == 422
    assert crear_producto(c).status_code == 200
    p = producto(sesiones, "P1")
    assert p.stock == Decimal("3")
    r = c.post(f"/productos/{p.id}/stock", data={"cantidad": "-5", "motivo": "x", "csrf": csrf(c, "/productos")})
    assert "negativo" in r.text
    assert producto(sesiones, "P1").stock == Decimal("3")
    c.post(f"/productos/{p.id}/stock", data={"cantidad": "2", "motivo": "Compra", "csrf": csrf(c, "/productos")})
    assert producto(sesiones, "P1").stock == Decimal("5")
    assert "Compra" in c.get(f"/productos/{p.id}").text


def lineas(*pares):
    datos = {"producto_id": [], "cantidad": [], "descuento": []}
    for pid, cant in pares:
        datos["producto_id"].append(str(pid)); datos["cantidad"].append(cant); datos["descuento"].append("0")
    return datos


def test_facturar_descuenta_stock(web):
    c, svc, sesiones = web
    crear_cliente(c)
    crear_producto(c, "P1", stock="3")
    crear_producto(c, "S1", precio="5.50", iva="0", controla=False)
    p1, s1 = producto(sesiones, "P1"), producto(sesiones, "S1")
    with sesiones() as db:
        cid = db.query(Cliente).one().id

    calc = c.post("/facturar/calcular", data={"cliente_id": str(cid), "forma_pago": "01",
                                              **lineas((p1.id, "2"), (s1.id, "1"))}).json()
    assert calc["total"] == "28.50" and calc["error"] is None

    # Más de lo que hay: no se emite nada
    r = c.post("/facturar", data={"cliente_id": str(cid), "forma_pago": "01", "csrf": csrf(c, "/facturar"),
                                  **lineas((p1.id, "4"))})
    assert r.status_code == 422 and "Stock insuficiente" in r.text
    assert svc.almacen.listar(10) == []

    r = c.post("/facturar", data={"cliente_id": str(cid), "forma_pago": "01", "nota": "Gracias",
                                  "csrf": csrf(c, "/facturar"), **lineas((p1.id, "2"), (s1.id, "1"))})
    assert r.status_code == 200 and "AUTORIZADO" in r.text and "JUAN PEREZ" in r.text
    assert "Anular" not in r.text
    assert producto(sesiones, "P1").stock == Decimal("1")
    clave = svc.almacen.listar(1)[0]["clave_acceso"]
    assert c.get(f"/facturas/{clave}/ride").content.startswith(b"%PDF")
    assert b"<factura" in c.get(f"/facturas/{clave}/xml").content
    assert clave in c.get("/facturas").text

    # Consumidor final, sin cliente
    r = c.post("/facturar", data={"cliente_id": "", "forma_pago": "01", "csrf": csrf(c, "/facturar"),
                                  **lineas((s1.id, "1"))})
    assert "CONSUMIDOR FINAL" in r.text


def test_devuelta_no_descuenta_y_reintento_devuelve(web):
    c, svc, sesiones = web
    crear_producto(c, "P1", stock="3")
    p1 = producto(sesiones, "P1")
    svc.cliente = ClienteSRI("1", transporte=transporte(DEVUELTA, []))
    r = c.post("/facturar", data={"cliente_id": "", "forma_pago": "01", "csrf": csrf(c, "/facturar"),
                                  **lineas((p1.id, "1"))})
    assert "DEVUELTA" in r.text and "ARCHIVO NO CUMPLE" in r.text
    assert producto(sesiones, "P1").stock == Decimal("3")

    # Queda pendiente (sin red): descuenta; luego el SRI la devuelve: vuelve al inventario
    import httpx
    def caido(request):
        raise httpx.ConnectError("sin red")
    svc.cliente = ClienteSRI("1", transporte=httpx.MockTransport(caido))
    r = c.post("/facturar", data={"cliente_id": "", "forma_pago": "01", "csrf": csrf(c, "/facturar"),
                                  **lineas((p1.id, "2"))})
    assert "PENDIENTE DE ENVÍO" in r.text
    assert producto(sesiones, "P1").stock == Decimal("1")
    clave = svc.almacen.listar(1)[0]["clave_acceso"]
    svc.cliente = ClienteSRI("1", transporte=transporte(DEVUELTA, []))
    r = c.post(f"/facturas/{clave}/reintentar", data={"csrf": csrf(c, "/")})
    assert "volvieron al inventario" in r.text
    assert producto(sesiones, "P1").stock == Decimal("3")
    c.post(f"/facturas/{clave}/reintentar", data={"csrf": csrf(c, "/")})
    assert producto(sesiones, "P1").stock == Decimal("3")  # no se devuelve dos veces


def test_sin_configuracion_sri_la_web_sigue(tmp_path, monkeypatch):
    monkeypatch.setenv("FE_EMISOR_JSON", str(tmp_path / "no-existe.json"))
    monkeypatch.setenv("FE_CERT_P12", str(tmp_path / "no-existe.p12"))
    monkeypatch.setenv("FE_DB_URL", f"sqlite:///{tmp_path / 'web.db'}")
    with TestClient(crear_app()) as c:
        c.post("/configuracion-inicial", data={"nombre": "A", "usuario": "a", "clave": CLAVE,
                                               "clave2": CLAVE, "csrf": csrf(c, "/configuracion-inicial")})
        r = c.get("/")
        assert r.status_code == 200 and "no está disponible" in r.text
        assert crear_producto(c).status_code == 200


def test_borrador_y_vista_previa(web):
    c, svc, sesiones = web
    crear_cliente(c)
    crear_producto(c, "P1", stock="3")
    p1 = producto(sesiones, "P1")
    with sesiones() as db:
        cid = db.query(Cliente).one().id

    # Vista previa: PDF marcado, sin número, sin SRI, sin stock
    r = c.post("/facturar/previa", data={"cliente_id": str(cid), "forma_pago": "01",
                                         "csrf": csrf(c, "/facturar"), **lineas((p1.id, "2"))})
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert svc.almacen.listar(10) == [] and producto(sesiones, "P1").stock == Decimal("3")
    assert c.post("/facturar/previa", data={"csrf": csrf(c, "/facturar"), **lineas((p1.id, "9"))}).status_code == 422

    # Borrador incompleto se guarda igual
    r = c.post("/facturar", data={"accion": "borrador", "cliente_id": str(cid), "forma_pago": "01",
                                  "nota": "pendiente", "csrf": csrf(c, "/facturar"), **lineas((p1.id, ""))})
    assert "Borrador guardado" in r.text and "Borrador de factura" in r.text
    bid = re.search(r'name="borrador_id" value="(\d+)"', r.text).group(1)
    assert "incompleto" in c.get("/facturas").text
    assert svc.almacen.listar(10) == [] and producto(sesiones, "P1").stock == Decimal("3")

    # Se completa y se emite: el borrador desaparece
    c.post("/facturar", data={"accion": "borrador", "borrador_id": bid, "cliente_id": str(cid),
                              "forma_pago": "01", "csrf": csrf(c, "/facturar"), **lineas((p1.id, "2"))})
    r = c.post("/facturar", data={"accion": "emitir", "borrador_id": bid, "cliente_id": str(cid),
                                  "forma_pago": "01", "csrf": csrf(c, "/facturar"), **lineas((p1.id, "2"))})
    assert "AUTORIZADO" in r.text
    assert "Borradores sin emitir" not in c.get("/facturas").text
    assert producto(sesiones, "P1").stock == Decimal("1")
