"""Importación de productos desde Excel (formato de otro sistema y formato propio)."""
import io
import re
import zipfile
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select

from facturacion.web.db import Producto, crear_motor, fabrica_sesiones
from facturacion.web.importar import (ErrorImportacion, codigo_iva_desde, importar_archivo,
                                      interpretar, leer_xlsx)

from test_web import csrf, web, entorno  # noqa: F401  (fixtures)

MUESTRA = (Path(__file__).parent / "datos" / "muestra_otro_sistema.xlsx").read_bytes()


def xlsx(filas):
    """Excel mínimo con textos en línea, como lo generan otros programas."""
    def celda(ref, v):
        if isinstance(v, (int, float, Decimal)):
            return f'<c r="{ref}"><v>{v}</v></c>'
        return f'<c r="{ref}" t="inlineStr"><is><t>{v}</t></is></c>'
    xml_filas = "".join(
        f'<row r="{i}">' + "".join(celda(f"{chr(65 + j)}{i}", v) for j, v in enumerate(f) if v is not None) + "</row>"
        for i, f in enumerate(filas, 1))
    hoja = ('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f"<sheetData>{xml_filas}</sheetData></worksheet>")
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("xl/worksheets/sheet1.xml", hoja)
    return b.getvalue()


@pytest.fixture
def db(tmp_path):
    return fabrica_sesiones(crear_motor(f"sqlite:///{tmp_path / 'p.db'}"))()


def test_lee_excel_de_otro_sistema():
    filas = leer_xlsx(MUESTRA)
    assert filas[1][:3] == ["#", "Codigo", "Nombre"]
    assert filas[2][6] == Decimal("1437.5")


def test_interpreta_otro_sistema_precio_con_iva_y_errores():
    res = interpretar(MUESTRA, "4")
    assert res.precio_incluye_iva and not res.usa_columna_iva
    por_codigo = {f.codigo: f for f in res.filas}
    assert por_codigo["EQ-01"].descripcion == "EQUIPO DE PRUEBA"  # usa Nombre, no la unidad
    assert por_codigo["EQ-01"].precio == Decimal("1250.000000")
    assert por_codigo["PR2"].descripcion == "LAPIZ UNIDAD"
    errores = " | ".join(m for _, m in res.errores)
    assert "Sin código" in errores and "código repetido" in errores and "precio negativo" in errores
    assert any("precio en cero" in m for _, m in res.avisos)


def test_sin_columna_iva_exige_tarifa():
    with pytest.raises(ErrorImportacion, match="elige qué tarifa"):
        interpretar(MUESTRA, None)


def test_columna_iva_por_producto_y_tarifas_derogadas():
    datos = xlsx([["Código", "Descripción", "Precio con IVA", "IVA"],
                  ["A1", "Arroz", 1.5, "0 %"],
                  ["S1", "Salsa", 2.3, 15],
                  ["V1", "Vieja", 1.12, "12%"],
                  ["N1", "Servicio", 10, "No objeto"]])
    res = interpretar(datos, None)
    assert {f.codigo: (f.codigo_iva, f.precio) for f in res.filas} == {
        "A1": ("0", Decimal("1.500000")), "S1": ("4", Decimal("2.000000")), "N1": ("6", Decimal("10.000000"))}
    assert "derogada" in res.errores[0][1]


def test_precio_sin_iva_y_codigos():
    datos = xlsx([["Codigo", "Descripcion", "Precio"], ["x1", "Uno", "3,50"]])
    f = interpretar(datos, "4").filas[0]
    assert (f.codigo, f.precio) == ("X1", Decimal("3.500000"))
    assert [codigo_iva_desde(v) for v in ("15%", Decimal("0.15"), "Exento de IVA", "14")] == ["4", "4", "7", None]


def test_importa_y_actualiza_sin_tocar_stock(db):
    res = importar_archivo(db, MUESTRA, "0")
    assert (res.cuenta("nuevo"), res.cuenta("actualizar")) == (4, 0)
    cuaderno = db.scalar(select(Producto).where(Producto.codigo == "PR1"))
    cuaderno.controla_stock, cuaderno.stock = True, Decimal("7")
    db.commit()
    otra = xlsx([["Código", "Descripción", "Precio", "IVA"], ["PR1", "CUADERNO GRANDE", 0.40, 0],
                 ["PR2", "LAPIZ UNIDAD", 0.19, 0]])
    res = importar_archivo(db, otra, None)
    assert (res.cuenta("nuevo"), res.cuenta("actualizar"), res.cuenta("igual")) == (0, 1, 1)
    db.refresh(cuaderno)
    assert (cuaderno.descripcion, cuaderno.precio, cuaderno.stock) == ("CUADERNO GRANDE", Decimal("0.4"), Decimal("7"))


def test_archivo_que_no_es_excel():
    with pytest.raises(ErrorImportacion, match="no es un Excel"):
        interpretar(b"hola", "4")


def test_pantalla_revisar_e_importar(web):  # noqa: F811
    c, _, sesiones = web
    assert "Importar desde Excel" in c.get("/productos").text
    token = csrf(c, "/productos/importar")
    r = c.post("/productos/importar", data={"csrf": token, "iva": "4", "accion": "revisar"},
               files={"archivo": ("Productos.xlsx", MUESTRA)})
    assert r.status_code == 200 and "4</b> nuevos" in r.text and "Fila 6" in r.text
    with sesiones() as s:
        assert s.scalar(select(Producto).where(Producto.codigo == "EQ-01")) is None
    contenido = re.search(r'name="contenido" value="([^"]+)"', r.text).group(1)
    r = c.post("/productos/importar", data={"csrf": token, "iva": "4", "accion": "importar",
                                            "contenido": contenido})
    assert r.status_code == 200 and "4 productos nuevos" in r.text
    with sesiones() as s:
        p = s.scalar(select(Producto).where(Producto.codigo == "EQ-01"))
        assert (p.precio, p.codigo_iva, p.controla_stock) == (Decimal("1250"), "4", False)


def test_pantalla_sin_tarifa_avisa(web):  # noqa: F811
    c, _, _ = web
    r = c.post("/productos/importar", data={"csrf": csrf(c, "/productos/importar"), "accion": "revisar"},
               files={"archivo": ("Productos.xlsx", MUESTRA)})
    assert r.status_code == 422 and "elige qué tarifa" in r.text
