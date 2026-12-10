"""Pantallas del facturero."""
import base64
import binascii
import json
from html import escape
from decimal import Decimal
from pathlib import Path

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from sqlalchemy import extract, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import catalogos
from ..calculos import calcular
from ..lector_xml import XMLNoValido, leer_factura
from ..identificacion import cedula_valida, ruc_formato_valido
from . import compras as compras_mod
from .db import (CATEGORIAS_GASTO, Borrador, Cliente, Cobro, Compra, MovimientoStock, Producto,
                 Usuario)
from .importar import ErrorImportacion, importar_archivo
from .negocio import (ESTADOS_QUE_DESCUENTAN, ajustar_stock, armar_factura, decimal,
                      descontar_stock, devolver_stock, hoy_ecuador, nombres_clientes)
from .reportes import MESES_LARGOS, anios_disponibles, datos_panel
from .seguridad import csrf_valido, hash_clave, token_csrf, verificar_clave

plantillas = Jinja2Templates(directory=str(Path(__file__).parent / "plantillas"))
plantillas.env.globals.update(
    TIPOS_ID={k: v for k, v in catalogos.TIPOS_IDENTIFICACION.items() if k != "07"},
    TARIFAS={k: v[1] for k, v in catalogos.TARIFAS_IVA_VIGENTES.items()},
    FORMAS_PAGO=catalogos.FORMAS_PAGO,
    CATEGORIAS=CATEGORIAS_GASTO,
)


def _num(valor, decimales=2):
    if valor is None or valor == "":
        return ""
    return f"{Decimal(str(valor)):,.{decimales}f}"


plantillas.env.filters["num"] = _num

rutas = APIRouter()


class NoAutenticado(Exception):
    pass


# --- dependencias ------------------------------------------------------------

def bd(request: Request):
    sesion = request.app.state.sesiones()
    try:
        yield sesion
    finally:
        sesion.close()


def usuario_actual(request: Request, db: Session = Depends(bd)) -> Usuario:
    uid = request.session.get("uid")
    u = db.get(Usuario, uid) if uid else None
    if u is None or not u.activo:
        raise NoAutenticado()
    request.state.usuario = u
    return u


async def verificar_csrf(request: Request):
    if request.method == "POST":
        form = await request.form()
        if not csrf_valido(request.session, form.get("csrf")):
            raise HTTPException(400, "El formulario caducó. Vuelve a cargar la página.")


def render(request: Request, plantilla: str, contexto: dict | None = None, codigo: int = 200):
    ctx = dict(contexto or {})
    ctx.setdefault("usuario", getattr(request.state, "usuario", None))
    ctx["csrf"] = token_csrf(request.session)
    ctx["emisor"] = request.app.state.emisor
    ctx["aviso"] = request.session.pop("aviso", None)
    ctx["pruebas"] = getattr(request.app.state.emisor, "ambiente", "1") == "1"
    return plantillas.TemplateResponse(request, plantilla, ctx, status_code=codigo)


def avisar(request: Request, texto: str):
    request.session["aviso"] = texto


def ir(url: str):
    return RedirectResponse(url, status_code=303)


# --- inicio de sesión --------------------------------------------------------

@rutas.get("/entrar", response_class=HTMLResponse)
def entrar_form(request: Request, db: Session = Depends(bd)):
    if db.scalar(select(func.count()).select_from(Usuario)) == 0:
        return ir("/configuracion-inicial")
    return render(request, "entrar.html")


@rutas.post("/entrar", dependencies=[Depends(verificar_csrf)])
def entrar(request: Request, usuario: str = Form(...), clave: str = Form(...),
           db: Session = Depends(bd)):
    u = db.scalar(select(Usuario).where(Usuario.usuario == usuario.strip().lower()))
    if u is None or not u.activo or not verificar_clave(clave, u.clave_hash):
        return render(request, "entrar.html", {"error": "Usuario o contraseña incorrectos",
                                               "usuario_previo": usuario}, 401)
    request.session.clear()
    request.session["uid"] = u.id
    return ir("/")


@rutas.post("/salir", dependencies=[Depends(verificar_csrf)])
def salir(request: Request):
    request.session.clear()
    return ir("/entrar")


@rutas.get("/configuracion-inicial", response_class=HTMLResponse)
def inicial_form(request: Request, db: Session = Depends(bd)):
    if db.scalar(select(func.count()).select_from(Usuario)) > 0:
        return ir("/entrar")
    return render(request, "inicial.html")


@rutas.post("/configuracion-inicial", dependencies=[Depends(verificar_csrf)])
def inicial(request: Request, nombre: str = Form(...), usuario: str = Form(...),
            clave: str = Form(...), clave2: str = Form(...), db: Session = Depends(bd)):
    if db.scalar(select(func.count()).select_from(Usuario)) > 0:
        return ir("/entrar")
    error = _validar_clave(clave, clave2)
    if error:
        return render(request, "inicial.html", {"error": error, "nombre": nombre,
                                                "usuario_previo": usuario}, 422)
    u = Usuario(usuario=usuario.strip().lower(), nombre=nombre.strip(), clave_hash=hash_clave(clave))
    db.add(u)
    db.commit()
    request.session.clear()
    request.session["uid"] = u.id
    avisar(request, "Usuario creado. Ya puedes registrar tus productos y clientes.")
    return ir("/")


def _validar_clave(clave: str, clave2: str) -> str | None:
    if len(clave) < 10:
        return "La contraseña debe tener al menos 10 caracteres"
    if clave != clave2:
        return "Las contraseñas no coinciden"
    return None


@rutas.get("/usuarios", response_class=HTMLResponse)
def usuarios(request: Request, u: Usuario = Depends(usuario_actual), db: Session = Depends(bd)):
    lista = db.scalars(select(Usuario).order_by(Usuario.nombre)).all()
    return render(request, "usuarios.html", {"usuarios": lista})


@rutas.post("/usuarios", dependencies=[Depends(verificar_csrf)])
def crear_usuario(request: Request, nombre: str = Form(...), usuario: str = Form(...),
                  clave: str = Form(...), clave2: str = Form(...),
                  u: Usuario = Depends(usuario_actual), db: Session = Depends(bd)):
    error = _validar_clave(clave, clave2)
    if not error and db.scalar(select(Usuario).where(Usuario.usuario == usuario.strip().lower())):
        error = "Ese usuario ya existe"
    if error:
        lista = db.scalars(select(Usuario).order_by(Usuario.nombre)).all()
        return render(request, "usuarios.html", {"usuarios": lista, "error": error}, 422)
    db.add(Usuario(usuario=usuario.strip().lower(), nombre=nombre.strip(), clave_hash=hash_clave(clave)))
    db.commit()
    avisar(request, "Usuario creado")
    return ir("/usuarios")


@rutas.post("/usuarios/clave", dependencies=[Depends(verificar_csrf)])
def cambiar_clave(request: Request, actual: str = Form(...), clave: str = Form(...),
                  clave2: str = Form(...), u: Usuario = Depends(usuario_actual),
                  db: Session = Depends(bd)):
    error = None if verificar_clave(actual, u.clave_hash) else "La contraseña actual no es correcta"
    error = error or _validar_clave(clave, clave2)
    if error:
        lista = db.scalars(select(Usuario).order_by(Usuario.nombre)).all()
        return render(request, "usuarios.html", {"usuarios": lista, "error": error}, 422)
    u = db.get(Usuario, u.id)
    u.clave_hash = hash_clave(clave)
    db.commit()
    avisar(request, "Contraseña cambiada")
    return ir("/usuarios")


# --- inicio ------------------------------------------------------------------

@rutas.get("/", response_class=HTMLResponse)
def inicio(request: Request, u: Usuario = Depends(usuario_actual), db: Session = Depends(bd)):
    facturas = []
    svc = request.app.state.servicio
    if svc:
        facturas = svc.almacen.listar(8)
        nombres = nombres_clientes(db, {f["identificacion_comprador"] for f in facturas})
        for f in facturas:
            f["cliente"] = nombres.get(f["identificacion_comprador"], f["identificacion_comprador"])
    bajos = db.scalars(select(Producto).where(Producto.activo, Producto.controla_stock,
                                              Producto.stock <= 5).order_by(Producto.stock).limit(8)).all()
    return render(request, "inicio.html", {
        "facturas": facturas, "bajos": bajos, "borradores": _borradores(db)[:5],
        "n_clientes": db.scalar(select(func.count()).select_from(Cliente).where(Cliente.activo)),
        "n_productos": db.scalar(select(func.count()).select_from(Producto).where(Producto.activo)),
        "error_servicio": request.app.state.error_servicio,
    })


# --- clientes ----------------------------------------------------------------

@rutas.get("/clientes", response_class=HTMLResponse)
def clientes(request: Request, q: str = "", u: Usuario = Depends(usuario_actual),
             db: Session = Depends(bd)):
    consulta = select(Cliente).where(Cliente.activo).order_by(Cliente.razon_social)
    if q.strip():
        patron = f"%{q.strip()}%"
        consulta = consulta.where(or_(Cliente.razon_social.ilike(patron),
                                      Cliente.identificacion.ilike(patron)))
    return render(request, "clientes.html", {"clientes": db.scalars(consulta.limit(200)).all(), "q": q})


@rutas.get("/clientes/nuevo", response_class=HTMLResponse)
def cliente_nuevo(request: Request, u: Usuario = Depends(usuario_actual)):
    return render(request, "cliente_form.html", {"c": {}})


@rutas.get("/clientes/{cid}", response_class=HTMLResponse)
def cliente_editar(request: Request, cid: int, u: Usuario = Depends(usuario_actual),
                   db: Session = Depends(bd)):
    c = db.get(Cliente, cid)
    if c is None:
        raise HTTPException(404)
    return render(request, "cliente_form.html", {"c": c})


def _validar_cliente(tipo, ident, razon, email):
    if tipo not in ("04", "05", "06", "08"):
        return "Tipo de identificación inválido"
    if not razon.strip():
        return "La razón social o nombre es obligatorio"
    if tipo == "05" and not cedula_valida(ident):
        return "La cédula no es válida"
    if tipo == "04" and not ruc_formato_valido(ident):
        return "El RUC debe tener 13 dígitos"
    if not ident or len(ident) > 20:
        return "Identificación inválida"
    if email and "@" not in email:
        return "Correo inválido"
    return None


@rutas.post("/clientes", dependencies=[Depends(verificar_csrf)])
async def cliente_guardar(request: Request, u: Usuario = Depends(usuario_actual),
                          db: Session = Depends(bd)):
    f = await request.form()
    cid = f.get("id")
    datos = {
        "tipo_identificacion": f.get("tipo_identificacion", ""),
        "identificacion": f.get("identificacion", "").strip(),
        "razon_social": f.get("razon_social", "").strip().upper(),
        "direccion": f.get("direccion", "").strip() or None,
        "email": f.get("email", "").strip() or None,
    }
    error = _validar_cliente(datos["tipo_identificacion"], datos["identificacion"],
                             datos["razon_social"], datos["email"])
    c = db.get(Cliente, int(cid)) if cid else Cliente()
    if not error:
        for k, v in datos.items():
            setattr(c, k, v)
        db.add(c)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            error = "Ya existe un cliente con esa identificación"
    if error:
        return render(request, "cliente_form.html", {"c": {**datos, "id": cid}, "error": error}, 422)
    avisar(request, f"Cliente {c.razon_social} guardado")
    volver = request.query_params.get("volver") or ""
    return ir(volver if volver.startswith("/") and not volver.startswith("//") else "/clientes")


@rutas.post("/clientes/{cid}/archivar", dependencies=[Depends(verificar_csrf)])
def cliente_archivar(request: Request, cid: int, u: Usuario = Depends(usuario_actual),
                     db: Session = Depends(bd)):
    c = db.get(Cliente, cid)
    if c:
        c.activo = False  # se archiva, no se borra: puede tener facturas emitidas
        db.commit()
        avisar(request, f"Cliente {c.razon_social} archivado")
    return ir("/clientes")


# --- productos ---------------------------------------------------------------

@rutas.get("/productos", response_class=HTMLResponse)
def productos(request: Request, q: str = "", u: Usuario = Depends(usuario_actual),
              db: Session = Depends(bd)):
    consulta = select(Producto).where(Producto.activo).order_by(Producto.descripcion)
    if q.strip():
        patron = f"%{q.strip()}%"
        consulta = consulta.where(or_(Producto.descripcion.ilike(patron), Producto.codigo.ilike(patron)))
    return render(request, "productos.html", {"productos": db.scalars(consulta.limit(300)).all(), "q": q})


MAX_EXCEL = 5 * 1024 * 1024


@rutas.get("/productos/importar", response_class=HTMLResponse)
def productos_importar(request: Request, u: Usuario = Depends(usuario_actual)):
    return render(request, "productos_importar.html", {"iva": ""})


@rutas.post("/productos/importar", response_class=HTMLResponse, dependencies=[Depends(verificar_csrf)])
async def productos_importar_post(request: Request, u: Usuario = Depends(usuario_actual),
                                  db: Session = Depends(bd)):
    f = await request.form()
    iva = f.get("iva", "")
    accion = f.get("accion", "revisar")
    archivo = f.get("archivo")
    contenido = b""
    if archivo is not None and hasattr(archivo, "read"):
        contenido = await archivo.read(MAX_EXCEL + 1)
    if not contenido and f.get("contenido"):
        try:
            contenido = base64.b64decode(f.get("contenido"), validate=True)
        except (binascii.Error, ValueError):
            contenido = b""
    ctx = {"iva": iva}
    if not contenido:
        return render(request, "productos_importar.html", {**ctx, "error": "Elige el archivo Excel (.xlsx)"}, 422)
    if len(contenido) > MAX_EXCEL:
        return render(request, "productos_importar.html", {**ctx, "error": "El archivo pasa de 5 MB"}, 422)
    try:
        res = importar_archivo(db, contenido, iva or None, solo_revisar=accion != "importar")
    except ErrorImportacion as exc:
        return render(request, "productos_importar.html", {**ctx, "error": str(exc)}, 422)
    except IntegrityError:
        db.rollback()
        return render(request, "productos_importar.html",
                      {**ctx, "error": "No se pudo guardar: otro usuario cambió los productos a la vez. Intenta de nuevo."}, 409)
    if accion == "importar":
        avisar(request, f"Importación lista: {res.cuenta('nuevo')} productos nuevos, "
                        f"{res.cuenta('actualizar')} actualizados, {res.cuenta('igual')} sin cambios"
                        + (f", {len(res.errores)} filas con error no se importaron" if res.errores else ""))
        return ir("/productos")
    return render(request, "productos_importar.html",
                  {**ctx, "res": res, "contenido": base64.b64encode(contenido).decode()})


@rutas.get("/productos/nuevo", response_class=HTMLResponse)
def producto_nuevo(request: Request, u: Usuario = Depends(usuario_actual)):
    return render(request, "producto_form.html", {"p": {"codigo_iva": "4"}})


@rutas.get("/productos/{pid}", response_class=HTMLResponse)
def producto_editar(request: Request, pid: int, u: Usuario = Depends(usuario_actual),
                    db: Session = Depends(bd)):
    p = db.get(Producto, pid)
    if p is None:
        raise HTTPException(404)
    movs = db.scalars(select(MovimientoStock).where(MovimientoStock.producto_id == pid)
                      .order_by(MovimientoStock.fecha.desc()).limit(20)).all()
    return render(request, "producto_form.html", {"p": p, "movimientos": movs})


@rutas.post("/productos", dependencies=[Depends(verificar_csrf)])
async def producto_guardar(request: Request, u: Usuario = Depends(usuario_actual),
                           db: Session = Depends(bd)):
    f = await request.form()
    pid = f.get("id")
    datos = {"codigo": f.get("codigo", "").strip().upper(),
             "descripcion": f.get("descripcion", "").strip(),
             "codigo_iva": f.get("codigo_iva", ""),
             "controla_stock": f.get("controla_stock") == "1"}
    error = None
    try:
        datos["precio"] = decimal(f.get("precio"), "Precio")
        if datos["precio"] < 0 or datos["precio"].as_tuple().exponent < -6:
            error = "El precio debe ser positivo y con máximo 6 decimales"
    except ValueError as exc:
        error = str(exc)
    if not error and (not datos["codigo"] or len(datos["codigo"]) > 25):
        error = "El código es obligatorio (máximo 25 caracteres)"
    if not error and not datos["descripcion"]:
        error = "La descripción es obligatoria"
    if not error and datos["codigo_iva"] not in catalogos.TARIFAS_IVA_VIGENTES:
        error = "Elige una tarifa de IVA vigente"
    p = db.get(Producto, int(pid)) if pid else None
    stock_inicial = Decimal("0")
    if not error and p is None and datos["controla_stock"]:
        try:
            stock_inicial = decimal(f.get("stock_inicial"), "Stock inicial", "0")
            if stock_inicial < 0:
                error = "El stock inicial no puede ser negativo"
        except ValueError as exc:
            error = str(exc)
    if error:
        return render(request, "producto_form.html", {"p": {**datos, "id": pid,
                                                             "precio": f.get("precio")},
                                                       "error": error}, 422)
    nuevo = p is None
    p = p or Producto(stock=Decimal("0"))
    for k, v in datos.items():
        setattr(p, k, v)
    db.add(p)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return render(request, "producto_form.html", {"p": {**datos, "id": pid},
                                                       "error": "Ya existe un producto con ese código"}, 422)
    if nuevo and stock_inicial > 0:
        ajustar_stock(db, p, stock_inicial, "Stock inicial", u.id)
    avisar(request, f"Producto {p.codigo} guardado")
    return ir("/productos")


@rutas.post("/productos/{pid}/stock", dependencies=[Depends(verificar_csrf)])
def producto_stock(request: Request, pid: int, cantidad: str = Form(...),
                   motivo: str = Form(""), u: Usuario = Depends(usuario_actual),
                   db: Session = Depends(bd)):
    p = db.get(Producto, pid)
    if p is None:
        raise HTTPException(404)
    try:
        ajustar_stock(db, p, decimal(cantidad, "Cantidad"), motivo.strip() or "Ajuste manual", u.id)
        avisar(request, f"Stock de {p.codigo} actualizado: {p.stock.normalize():f}")
    except ValueError as exc:
        avisar(request, f"No se ajustó el stock: {exc}")
    return ir(f"/productos/{pid}")


@rutas.post("/productos/{pid}/archivar", dependencies=[Depends(verificar_csrf)])
def producto_archivar(request: Request, pid: int, u: Usuario = Depends(usuario_actual),
                      db: Session = Depends(bd)):
    p = db.get(Producto, pid)
    if p:
        p.activo = False
        db.commit()
        avisar(request, f"Producto {p.codigo} archivado")
    return ir("/productos")


# --- facturas ----------------------------------------------------------------

def _servicio(request: Request):
    svc = request.app.state.servicio
    if svc is None:
        raise HTTPException(503, "La facturación no está disponible: "
                                 + (request.app.state.error_servicio or "revisa el .env"))
    return svc


@rutas.get("/facturas", response_class=HTMLResponse)
def facturas(request: Request, u: Usuario = Depends(usuario_actual), db: Session = Depends(bd)):
    svc = _servicio(request)
    lista = svc.almacen.listar(200)
    nombres = nombres_clientes(db, {f["identificacion_comprador"] for f in lista})
    for f in lista:
        f["cliente"] = nombres.get(f["identificacion_comprador"], f["identificacion_comprador"])
    return render(request, "facturas.html", {"facturas": lista, "borradores": _borradores(db)})


def _borradores(db: Session) -> list[dict]:
    filas = db.execute(select(Borrador, Cliente.razon_social).outerjoin(Cliente, Borrador.cliente_id == Cliente.id)
                       .order_by(Borrador.actualizado.desc()).limit(50)).all()
    return [{"id": b.id, "cliente": nombre or "CONSUMIDOR FINAL", "total": b.total,
             "lineas": len(json.loads(b.lineas)), "actualizado": b.actualizado} for b, nombre in filas]


def _datos_formulario(db: Session):
    return {
        "clientes": db.scalars(select(Cliente).where(Cliente.activo).order_by(Cliente.razon_social)).all(),
        "productos": db.scalars(select(Producto).where(Producto.activo).order_by(Producto.descripcion)).all(),
    }


@rutas.get("/facturar", response_class=HTMLResponse)
def facturar_form(request: Request, borrador: int | None = None,
                  u: Usuario = Depends(usuario_actual), db: Session = Depends(bd)):
    _servicio(request)
    ctx = _datos_formulario(db)
    if borrador:
        b = db.get(Borrador, borrador)
        if b is None:
            raise HTTPException(404)
        ctx["previo"] = {"borrador_id": b.id, "cliente_id": str(b.cliente_id or ""),
                         "forma_pago": b.forma_pago, "nota": b.nota, "lineas": json.loads(b.lineas)}
    return render(request, "facturar.html", ctx)


def _lineas(form) -> list[tuple[str, str, str]]:
    return list(zip(form.getlist("producto_id"), form.getlist("cantidad"), form.getlist("descuento")))


def _cliente_id(form) -> int | None:
    return int(form.get("cliente_id")) if form.get("cliente_id") else None


@rutas.post("/facturar/calcular")
async def facturar_calcular(request: Request, u: Usuario = Depends(usuario_actual),
                            db: Session = Depends(bd)):
    """Totales para mostrar mientras se llena el formulario (no numera ni envía)."""
    f = await request.form()
    try:
        factura, _ = armar_factura(db, _cliente_id(f), _lineas(f), f.get("forma_pago") or "01")
        t = calcular(factura)
    except (ValueError, ValidationError) as exc:
        return {"error": _mensaje(exc)}
    return {"subtotal": f"{t.total_sin_impuestos:.2f}", "descuento": f"{t.total_descuento:.2f}",
            "iva": [{"tarifa": catalogos.TARIFAS_IVA_VIGENTES[i.codigo_porcentaje][1],
                     "base": f"{i.base:.2f}", "valor": f"{i.valor:.2f}"} for i in t.impuestos],
            "total": f"{t.importe_total:.2f}", "error": "; ".join(t.errores) or None}


def _mensaje(exc) -> str:
    if isinstance(exc, ValidationError):
        return "; ".join(e["msg"].removeprefix("Value error, ") for e in exc.errors())
    return str(exc)


@rutas.post("/facturar/previa", dependencies=[Depends(verificar_csrf)])
async def facturar_previa(request: Request, u: Usuario = Depends(usuario_actual),
                          db: Session = Depends(bd)):
    """PDF de vista previa: no numera, no firma, no guarda, no envía."""
    svc = _servicio(request)
    f = await request.form()
    try:
        factura, _ = armar_factura(db, _cliente_id(f), _lineas(f), f.get("forma_pago") or "01",
                                   f.get("plazo"), f.get("nota"))
        pdf = svc.vista_previa(factura)
    except (ValueError, ValidationError) as exc:
        return HTMLResponse(f"<meta charset=utf-8><p style='font-family:sans-serif;padding:20px'>"
                            f"No se puede previsualizar: {escape(_mensaje(exc))}</p>", 422)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": 'inline; filename="vista-previa.pdf"'})


def _guardar_borrador(db: Session, f, usuario_id: int) -> Borrador:
    b = db.get(Borrador, int(f.get("borrador_id"))) if f.get("borrador_id") else None
    b = b or Borrador(usuario_id=usuario_id)
    cid = _cliente_id(f)
    b.cliente_id = cid if cid and db.get(Cliente, cid) else None
    b.forma_pago = f.get("forma_pago") or "01"
    b.nota = (f.get("nota") or "").strip()[:300] or None
    b.lineas = json.dumps([list(l) for l in _lineas(f) if str(l[0]).strip()])
    try:
        factura, _ = armar_factura(db, b.cliente_id, _lineas(f), b.forma_pago)
        b.total = f"{calcular(factura).importe_total:.2f}"
    except (ValueError, ValidationError):
        b.total = None  # incompleto: se puede guardar igual
    db.add(b)
    db.commit()
    return b


@rutas.post("/facturar", dependencies=[Depends(verificar_csrf)])
async def facturar(request: Request, u: Usuario = Depends(usuario_actual), db: Session = Depends(bd)):
    svc = _servicio(request)
    f = await request.form()
    if f.get("accion") == "borrador":
        b = _guardar_borrador(db, f, u.id)
        avisar(request, "Borrador guardado. No tiene número ni se envió al SRI; el stock no cambió.")
        return ir(f"/facturar?borrador={b.id}")
    try:
        factura, lineas = armar_factura(db, _cliente_id(f), _lineas(f), f.get("forma_pago") or "01",
                                        f.get("plazo"), f.get("nota"))
        resultado = svc.emitir(factura)
    except (ValueError, ValidationError) as exc:
        ctx = _datos_formulario(db)
        ctx.update({"error": _mensaje(exc), "previo": {
            "borrador_id": f.get("borrador_id"), "cliente_id": f.get("cliente_id"),
            "forma_pago": f.get("forma_pago"), "nota": f.get("nota"), "lineas": _lineas(f)}})
        return render(request, "facturar.html", ctx, 422)
    if f.get("borrador_id"):
        b = db.get(Borrador, int(f.get("borrador_id")))
        if b:
            db.delete(b)
            db.commit()
    if resultado["estado"] in ESTADOS_QUE_DESCUENTAN:
        try:
            descontar_stock(db, lineas, resultado["clave_acceso"], u.id)
        except ValueError as exc:  # muy raro: otra venta simultánea agotó el stock
            avisar(request, f"Factura emitida, pero revisa el inventario: {exc}")
    return ir(f"/facturas/{resultado['clave_acceso']}")


@rutas.post("/borradores/{bid}/eliminar", dependencies=[Depends(verificar_csrf)])
def borrador_eliminar(request: Request, bid: int, u: Usuario = Depends(usuario_actual),
                      db: Session = Depends(bd)):
    b = db.get(Borrador, bid)
    if b:
        db.delete(b)
        db.commit()
        avisar(request, "Borrador eliminado")
    return ir("/facturas")


@rutas.get("/facturas/{clave}", response_class=HTMLResponse)
def factura_detalle(request: Request, clave: str, u: Usuario = Depends(usuario_actual),
                    db: Session = Depends(bd)):
    svc = _servicio(request)
    if svc.almacen.obtener(clave) is None:
        raise HTTPException(404)
    r = svc._resumen(clave)
    registro = svc.almacen.obtener(clave)
    r["cliente"] = nombres_clientes(db, {registro["identificacion_comprador"]}).get(
        registro["identificacion_comprador"], registro["identificacion_comprador"])
    r["fecha_emision"] = registro["fecha_emision"]
    try:
        r["plazo"] = leer_factura(registro["xml_firmado"]).plazo_dias
    except XMLNoValido:
        r["plazo"] = None
    return render(request, "factura.html", {"f": r, "cobro": db.get(Cobro, clave)})


@rutas.post("/facturas/{clave}/correo", dependencies=[Depends(verificar_csrf)])
def factura_correo(request: Request, clave: str, destinatario: str = Form(""),
                   u: Usuario = Depends(usuario_actual)):
    svc = _servicio(request)
    try:
        r = svc.enviar_correo(clave, destinatario.strip() or None)
        avisar(request, {"SIN CORREO": "La factura no tiene correo del cliente"}.get(
            r["correo"], f"Correo: {r['correo']}"))
    except (KeyError, ValueError) as exc:
        avisar(request, f"No se envió: {exc}")
    return ir(f"/facturas/{clave}")


@rutas.post("/facturas/{clave}/reintentar", dependencies=[Depends(verificar_csrf)])
def factura_reintentar(request: Request, clave: str, u: Usuario = Depends(usuario_actual),
                       db: Session = Depends(bd)):
    svc = _servicio(request)
    try:
        r = svc.transmitir(clave)
    except KeyError:
        raise HTTPException(404)
    texto = f"Estado actual: {r['estado']}"
    if r["estado"] in ("DEVUELTA", "NO AUTORIZADO") and devolver_stock(db, clave, u.id):
        texto += ". Las unidades volvieron al inventario."
    avisar(request, texto)
    return ir(f"/facturas/{clave}")


@rutas.get("/facturas/{clave}/ride")
def factura_ride(request: Request, clave: str, u: Usuario = Depends(usuario_actual)):
    from ..ride import generar_ride
    svc = _servicio(request)
    r = svc.almacen.obtener(clave)
    if r is None:
        raise HTTPException(404)
    pdf = generar_ride(r["xml_firmado"], r["numero_autorizacion"],
                       r["fecha_autorizacion"])
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="RIDE-{r["estab"]}-{r["pto_emi"]}-{r["secuencial"]}.pdf"'})


@rutas.get("/facturas/{clave}/xml")
def factura_xml(request: Request, clave: str, u: Usuario = Depends(usuario_actual)):
    svc = _servicio(request)
    r = svc.almacen.obtener(clave)
    if r is None:
        raise HTTPException(404)
    contenido = svc.xml_autorizado_completo(clave) if r["estado"] == "AUTORIZADO" else r["xml_firmado"]
    return Response(contenido, media_type="application/xml",
                    headers={"Content-Disposition": f'attachment; filename="{clave}.xml"'})


# --- cobros ------------------------------------------------------------------

@rutas.post("/facturas/{clave}/cobro", dependencies=[Depends(verificar_csrf)])
def factura_cobro(request: Request, clave: str, cobrada: str = Form("1"), volver: str = Form(""),
                  u: Usuario = Depends(usuario_actual), db: Session = Depends(bd)):
    svc = _servicio(request)
    if svc.almacen.obtener(clave) is None:
        raise HTTPException(404)
    marca = db.get(Cobro, clave)
    if cobrada == "1" and marca is None:
        db.add(Cobro(clave_acceso=clave, fecha=hoy_ecuador(), usuario_id=u.id))
        avisar(request, "Factura marcada como cobrada")
    elif cobrada != "1" and marca is not None:
        db.delete(marca)
        avisar(request, "La factura vuelve a estar por cobrar")
    db.commit()
    return ir(volver if volver.startswith("/") and not volver.startswith("//") else f"/facturas/{clave}")


# --- compras y gastos --------------------------------------------------------

def _periodo(anio: int | None, mes: int | None) -> tuple[int, int | None]:
    hoy = hoy_ecuador()
    anio = anio if anio and 2000 <= anio <= 2100 else hoy.year
    mes = mes if mes and 1 <= mes <= 12 else None
    return anio, mes


@rutas.get("/compras", response_class=HTMLResponse)
def compras(request: Request, anio: int | None = None, mes: int | None = None, categoria: str = "",
            q: str = "", u: Usuario = Depends(usuario_actual), db: Session = Depends(bd)):
    anio, mes = _periodo(anio, mes)
    consulta = select(Compra).where(extract("year", Compra.fecha) == anio)
    if mes:
        consulta = consulta.where(extract("month", Compra.fecha) == mes)
    if categoria:
        consulta = consulta.where(Compra.categoria == categoria)
    if q.strip():
        patron = f"%{q.strip()}%"
        consulta = consulta.where(or_(Compra.proveedor_nombre.ilike(patron), Compra.descripcion.ilike(patron),
                                      Compra.numero.ilike(patron), Compra.proveedor_identificacion.ilike(patron)))
    lista = db.scalars(consulta.order_by(Compra.fecha.desc(), Compra.id.desc())).all()
    totales = {"subtotal": sum((c.subtotal for c in lista), Decimal("0")),
               "iva": sum((c.iva for c in lista), Decimal("0")),
               "total": sum((c.total for c in lista), Decimal("0"))}
    return render(request, "compras.html", {
        "compras": lista[:500], "n": len(lista), "totales": totales, "anio": anio, "mes": mes,
        "categoria": categoria, "q": q, "anios": anios_disponibles(db, _almacen(request)),
        "MESES": MESES_LARGOS})


def _almacen(request: Request):
    svc = request.app.state.servicio
    return svc.almacen if svc else None


def _ruc_propio(request: Request) -> str | None:
    return getattr(request.app.state.emisor, "ruc", None)


@rutas.get("/compras/nueva", response_class=HTMLResponse)
def compra_nueva(request: Request, u: Usuario = Depends(usuario_actual)):
    return render(request, "compra_form.html", {"c": {"fecha": hoy_ecuador().isoformat(), "tarifa": "15"}})


@rutas.get("/compras/importar", response_class=HTMLResponse)
def compras_importar(request: Request, u: Usuario = Depends(usuario_actual)):
    return render(request, "compras_importar.html", {})


@rutas.post("/compras/importar", response_class=HTMLResponse, dependencies=[Depends(verificar_csrf)])
async def compras_importar_post(request: Request, u: Usuario = Depends(usuario_actual),
                                db: Session = Depends(bd)):
    f = await request.form()
    archivos: list[tuple[str, bytes]] = []
    for a in f.getlist("archivos"):
        if hasattr(a, "read"):
            contenido = await a.read(compras_mod.MAX_TOTAL + 1)
            if contenido:
                archivos.append((a.filename or "archivo.xml", contenido))
    if not archivos:  # segundo paso: vuelven los archivos revisados
        for nombre, texto in zip(f.getlist("nombre"), f.getlist("contenido")):
            try:
                archivos.append((nombre, base64.b64decode(texto, validate=True)))
            except (binascii.Error, ValueError):
                archivos.append((nombre, b""))
    if not archivos:
        return render(request, "compras_importar.html", {"error": "Elige uno o más archivos XML (o un .zip)"}, 422)
    try:
        revisiones = compras_mod.revisar(db, archivos, _ruc_propio(request))
    except compras_mod.ErrorCompra as exc:
        return render(request, "compras_importar.html", {"error": str(exc)}, 422)

    if f.get("accion") == "importar":
        elegidos = set(f.getlist("incluir"))
        hechas = 0
        for i, rv in enumerate(revisiones):
            if rv.importable and str(i) in elegidos:
                compras_mod.guardar_xml(db, rv, f.get(f"categoria_{i}") or rv.categoria, u.id)
                hechas += 1
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return render(request, "compras_importar.html",
                          {"error": "Otra persona registró alguna de estas facturas a la vez. Vuelve a intentarlo."}, 409)
        avisar(request, f"Se registraron {hechas} compra{'s' if hechas != 1 else ''}.")
        return ir("/compras" + (f"?anio={revisiones[0].factura.fecha.year}" if hechas and revisiones[0].factura else ""))

    return render(request, "compras_importar.html", {
        "revisiones": revisiones,
        "codificados": [base64.b64encode(rv.contenido).decode() for rv in revisiones]})


@rutas.get("/compras/{cid}", response_class=HTMLResponse)
def compra_editar(request: Request, cid: int, u: Usuario = Depends(usuario_actual), db: Session = Depends(bd)):
    c = db.get(Compra, cid)
    if c is None:
        raise HTTPException(404)
    return render(request, "compra_form.html", {"c": c, "detalles": json.loads(c.detalles or "[]")})


@rutas.post("/compras", dependencies=[Depends(verificar_csrf)])
async def compra_guardar(request: Request, u: Usuario = Depends(usuario_actual), db: Session = Depends(bd)):
    f = await request.form()
    cid = f.get("id")
    c = db.get(Compra, int(cid)) if cid else None
    if cid and c is None:
        raise HTTPException(404)
    if c is not None and c.origen == "xml":
        # De una factura electrónica solo se cambia la clasificación: los valores son los del SRI.
        if f.get("categoria") in CATEGORIAS_GASTO:
            c.categoria = f.get("categoria")
        c.descripcion = (f.get("descripcion") or "").strip()[:500] or None
        db.commit()
        avisar(request, "Compra actualizada")
        return ir(f"/compras?anio={c.fecha.year}")
    try:
        datos = compras_mod.datos_manual(f, hoy_ecuador())
    except (compras_mod.ErrorCompra, ValueError) as exc:
        previo = {k: f.get(k) for k in ("fecha", "proveedor_nombre", "proveedor_identificacion", "numero",
                                         "categoria", "descripcion", "subtotal_0", "subtotal_iva", "tarifa", "iva")}
        return render(request, "compra_form.html", {"c": {**previo, "id": cid}, "error": str(exc)}, 422)
    c = c or Compra(origen="manual", usuario_id=u.id)
    for k, v in datos.items():
        setattr(c, k, v)
    db.add(c)
    db.commit()
    avisar(request, f"{'Gasto' if not c.numero else 'Compra'} de $ {c.total:,.2f} registrado")
    destino = "/compras/nueva" if f.get("accion") == "otra" else f"/compras?anio={c.fecha.year}"
    return ir(destino)


@rutas.post("/compras/{cid}/eliminar", dependencies=[Depends(verificar_csrf)])
def compra_eliminar(request: Request, cid: int, u: Usuario = Depends(usuario_actual), db: Session = Depends(bd)):
    c = db.get(Compra, cid)
    if c:
        anio = c.fecha.year
        db.delete(c)
        db.commit()
        avisar(request, "Compra eliminada")
        return ir(f"/compras?anio={anio}")
    return ir("/compras")


# --- panel -------------------------------------------------------------------

@rutas.get("/panel", response_class=HTMLResponse)
def panel(request: Request, anio: int | None = None, u: Usuario = Depends(usuario_actual),
          db: Session = Depends(bd)):
    anio, _ = _periodo(anio, None)
    almacen = _almacen(request)
    return render(request, "panel.html", {
        "datos": datos_panel(db, almacen, anio), "anios": anios_disponibles(db, almacen),
        "anio": anio, "sin_servicio": almacen is None, "error_servicio": request.app.state.error_servicio})


@rutas.get("/panel/datos")
def panel_datos(request: Request, anio: int | None = None, mes: int | None = None,
                u: Usuario = Depends(usuario_actual), db: Session = Depends(bd)):
    anio, mes = _periodo(anio, mes)
    return datos_panel(db, _almacen(request), anio, mes)
