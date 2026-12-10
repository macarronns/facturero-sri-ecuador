"""Aplicación completa: pantallas web + API.

Para abrirla en tu Mac:
    uvicorn facturacion.app:app
y entra en http://127.0.0.1:8000
"""
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from . import api
from .almacen import Almacen
from .config import cargar_config, cargar_env
from .correo import config_correo_desde_entorno
from .firma import cargar_p12
from .servicio import ServicioFacturacion
from .sri_cliente import ClienteSRI
from .web.db import crear_motor, fabrica_sesiones
from .web.rutas import NoAutenticado, rutas, usuario_actual
from .web.seguridad import clave_secreta


def _iniciar(app: FastAPI):
    """Prepara la base de datos y el servicio de facturación."""
    if getattr(app.state, "sesiones", None) is None:
        app.state.sesiones = fabrica_sesiones(crear_motor())
    if getattr(app.state, "servicio", None) is not None:
        return
    app.state.servicio = None
    app.state.error_servicio = None
    try:
        cfg = cargar_config()
        app.state.emisor = cfg.emisor
        llave, cert = cargar_p12(cfg.cert_p12.read_bytes(), cfg.cert_clave)
        app.state.servicio = ServicioFacturacion(
            cfg.emisor, llave, cert, Almacen(cfg.ruta_db), ClienteSRI(cfg.emisor.ambiente),
            cfg.ruc_proveedor, correo=config_correo_desde_entorno())
    except Exception as exc:  # la web sigue sirviendo clientes y productos
        app.state.error_servicio = f"{type(exc).__name__}: {exc}"


def crear_app(servicio: ServicioFacturacion | None = None, sesiones=None) -> FastAPI:
    cargar_env(os.environ.get("FE_ENV", ".env"))

    @asynccontextmanager
    async def ciclo(app: FastAPI):
        _iniciar(app)
        yield

    app = FastAPI(title="Facturero electrónico", lifespan=ciclo, docs_url="/api/docs",
                  openapi_url="/api/openapi.json", redoc_url=None)
    app.state.servicio = servicio
    app.state.error_servicio = None
    app.state.sesiones = sesiones
    app.state.emisor = servicio.emisor if servicio else None
    app.add_middleware(
        SessionMiddleware, secret_key=clave_secreta(), session_cookie="facturero",
        max_age=12 * 3600, same_site="lax",
        https_only=os.environ.get("FE_COOKIE_SEGURA", "").lower() in ("1", "true", "si"))
    app.mount("/estaticos", StaticFiles(directory=Path(__file__).parent / "web" / "estaticos"),
              name="estaticos")

    @app.exception_handler(NoAutenticado)
    async def _sin_sesion(request: Request, exc: NoAutenticado):
        return RedirectResponse("/entrar", status_code=303)

    app.include_router(rutas)
    app.include_router(api.router, prefix="/api", dependencies=[Depends(usuario_actual)])
    return app


app = crear_app()
