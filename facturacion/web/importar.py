"""Importar productos desde un Excel (.xlsx), por ejemplo el que exportan otros sistemas de facturación.

Columnas que reconoce (en cualquier orden, sin importar tildes ni mayúsculas):
  - Código
  - Descripción del producto: "Descripción". Si también hay "Nombre" (como en
    algunos sistemas, donde "Descripcion" es la unidad de medida), se usa "Nombre".
  - Precio: "Precio + IVA" / "Precio con IVA" (incluye IVA) o "Precio" / "Precio sin IVA".
  - IVA (opcional): 0, 15, 5, "15 %", "No objeto", "Exento". Si falta, se usa la tarifa
    que elijas al importar.

Si el código ya existe se actualizan descripción, precio e IVA; el stock no se toca.
Se lee con la librería estándar de Python, sin instalar nada más.
"""
import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from xml.etree import ElementTree

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import catalogos
from .db import Producto

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
SEIS = Decimal("0.000001")
MAX_FILAS = 20000


class ErrorImportacion(ValueError):
    pass


# --- lectura del .xlsx ---------------------------------------------------------

def _columna(ref: str) -> int:
    n = 0
    for letra in re.match(r"[A-Z]+", ref).group():
        n = n * 26 + ord(letra) - 64
    return n - 1


def leer_xlsx(contenido: bytes) -> list[list]:
    """Devuelve las filas de la primera hoja como listas de valores (str o Decimal)."""
    try:
        z = zipfile.ZipFile(io.BytesIO(contenido))
    except zipfile.BadZipFile:
        raise ErrorImportacion("El archivo no es un Excel .xlsx válido")
    with z:
        nombres = set(z.namelist())
        compartidos = []
        if "xl/sharedStrings.xml" in nombres:
            for si in ElementTree.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", _NS):
                compartidos.append("".join(t.text or "" for t in si.iter(f"{{{_NS['m']}}}t")))
        hoja = _primera_hoja(z, nombres)
        raiz = ElementTree.fromstring(z.read(hoja))
    filas = []
    for fila in raiz.iterfind(".//m:sheetData/m:row", _NS):
        valores: dict[int, object] = {}
        for i, celda in enumerate(fila.findall("m:c", _NS)):
            col = _columna(celda.get("r")) if celda.get("r") else i
            tipo = celda.get("t")
            v = celda.find("m:v", _NS)
            if tipo == "s" and v is not None:
                valor = compartidos[int(v.text)]
            elif tipo == "inlineStr":
                valor = "".join(t.text or "" for t in celda.iter(f"{{{_NS['m']}}}t"))
            elif v is None or v.text is None:
                continue
            elif tipo in ("str", "e"):
                valor = v.text
            elif tipo == "b":
                valor = v.text == "1"
            else:
                try:
                    valor = Decimal(v.text)
                except InvalidOperation:
                    valor = v.text
            valores[col] = valor
        if valores:
            filas.append([valores.get(c) for c in range(max(valores) + 1)])
        if len(filas) > MAX_FILAS:
            raise ErrorImportacion(f"El archivo tiene más de {MAX_FILAS} filas")
    return filas


def _primera_hoja(z: zipfile.ZipFile, nombres: set[str]) -> str:
    try:
        libro = ElementTree.fromstring(z.read("xl/workbook.xml"))
        rid = libro.find("m:sheets/m:sheet", _NS).get(_REL)
        rels = ElementTree.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        for r in rels:
            if r.get("Id") == rid:
                destino = r.get("Target").lstrip("/")
                return destino if destino.startswith("xl/") else "xl/" + destino
    except (KeyError, AttributeError, ElementTree.ParseError):
        pass
    hojas = sorted(n for n in nombres if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
    if not hojas:
        raise ErrorImportacion("El Excel no tiene hojas")
    return hojas[0]


# --- interpretación ------------------------------------------------------------

def _clave(texto) -> str:
    texto = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9+]", "", texto.lower())


def _texto(valor) -> str:
    if valor is None:
        return ""
    if isinstance(valor, Decimal):
        valor = format(valor.normalize(), "f") if valor == valor.to_integral() else str(valor)
    return re.sub(r"\s+", " ", str(valor)).strip()


@dataclass
class Columnas:
    fila_encabezado: int
    codigo: int
    descripcion: int
    precio: int
    precio_incluye_iva: bool
    iva: int | None


def detectar_columnas(filas: list[list]) -> Columnas:
    for n, fila in enumerate(filas[:15]):
        claves = [_clave(v) for v in fila]
        if not any(c in ("codigo", "cod", "codigoprincipal") for c in claves):
            continue
        def buscar(*opciones, excluir=()):
            for i, c in enumerate(claves):
                if c in opciones and i not in excluir:
                    return i
            return None
        codigo = buscar("codigo", "cod", "codigoprincipal")
        descripcion = buscar("nombre", "producto") if buscar("nombre", "producto") is not None \
            else buscar("descripcion", "detalle")
        precio = None
        incluye = False
        for i, c in enumerate(claves):
            if c.startswith("precio") or c.startswith("pvp") or c == "pvp":
                sin = "sin" in c
                con = ("iva" in c or "+" in c) and not sin
                if precio is None or con:
                    precio, incluye = i, con
        iva = None
        for i, c in enumerate(claves):
            if i != precio and c in ("iva", "iva%", "tarifaiva", "tarifa", "ivaporcentaje", "porcentajeiva"):
                iva = i
        faltan = [n for n, v in (("Código", codigo), ("Descripción o Nombre", descripcion),
                                 ("Precio", precio)) if v is None]
        if faltan:
            raise ErrorImportacion("Faltan columnas en el Excel: " + ", ".join(faltan))
        return Columnas(n, codigo, descripcion, precio, incluye, iva)
    raise ErrorImportacion("No encontré la fila de títulos (debe tener una columna 'Código')")


_TARIFA_POR_TEXTO = {"0": "0", "15": "4", "5": "5", "8": "8", "noobjeto": "6", "noobjetode": "6",
                     "noobjetodeimpuesto": "6", "exento": "7", "exentode": "7"}


def codigo_iva_desde(valor) -> str | None:
    """Convierte lo que venga en la columna IVA al código del SRI (tabla 17)."""
    if valor is None or _texto(valor) == "":
        return None
    if isinstance(valor, Decimal):
        # Excel puede guardar 15 % como 0.15
        valor = valor * 100 if 0 < valor < 1 else valor
        texto = format(valor.normalize(), "f")
    else:
        texto = _clave(valor).replace("iva", "") or _clave(valor)
        texto = texto.rstrip("%")
    texto = texto.split(".")[0] if re.fullmatch(r"\d+(\.0+)?", texto) else texto
    return _TARIFA_POR_TEXTO.get(texto)


def precio_sin_iva(precio: Decimal, codigo_iva: str, incluye_iva: bool) -> Decimal:
    if not incluye_iva:
        return precio.quantize(SEIS, rounding=ROUND_HALF_UP)
    tarifa = catalogos.TARIFAS_IVA_VIGENTES[codigo_iva][0]
    return (precio / (1 + tarifa / 100)).quantize(SEIS, rounding=ROUND_HALF_UP)


@dataclass
class FilaProducto:
    fila: int  # número de fila en Excel (1 = primera)
    codigo: str
    descripcion: str
    precio: Decimal  # sin IVA
    codigo_iva: str
    precio_archivo: Decimal
    accion: str = ""  # nuevo / actualizar / igual


@dataclass
class Resultado:
    filas: list[FilaProducto] = field(default_factory=list)
    errores: list[tuple[int, str]] = field(default_factory=list)
    avisos: list[tuple[int, str]] = field(default_factory=list)
    precio_incluye_iva: bool = False
    usa_columna_iva: bool = False

    def cuenta(self, accion: str) -> int:
        return sum(1 for f in self.filas if f.accion == accion)


def interpretar(contenido: bytes, iva_por_defecto: str | None) -> Resultado:
    filas = leer_xlsx(contenido)
    col = detectar_columnas(filas)
    if col.iva is None and iva_por_defecto not in catalogos.TARIFAS_IVA_VIGENTES:
        raise ErrorImportacion("El Excel no trae columna de IVA: elige qué tarifa aplicar")
    res = Resultado(precio_incluye_iva=col.precio_incluye_iva, usa_columna_iva=col.iva is not None)
    vistos: dict[str, int] = {}
    for idx in range(col.fila_encabezado + 1, len(filas)):
        fila = filas[idx]
        n = idx + 1
        dato = lambda i: fila[i] if i is not None and i < len(fila) else None
        codigo = _texto(dato(col.codigo)).upper()
        descripcion = _texto(dato(col.descripcion))
        bruto = dato(col.precio)
        if not codigo and not descripcion and bruto is None:
            continue
        if not codigo:
            res.errores.append((n, f"Sin código ({descripcion or 'sin descripción'})"))
            continue
        if len(codigo) > 25:
            res.errores.append((n, f"{codigo}: el código tiene más de 25 caracteres"))
            continue
        if codigo in vistos:
            res.errores.append((n, f"{codigo}: código repetido (ya está en la fila {vistos[codigo]})"))
            continue
        vistos[codigo] = n
        if not descripcion:
            res.errores.append((n, f"{codigo}: sin descripción"))
            continue
        if len(descripcion) > 300:
            res.errores.append((n, f"{codigo}: la descripción pasa de 300 caracteres"))
            continue
        try:
            precio = bruto if isinstance(bruto, Decimal) else Decimal(_texto(bruto).replace(",", "."))
            if not precio.is_finite():
                raise InvalidOperation
        except (InvalidOperation, ValueError):
            res.errores.append((n, f"{codigo}: precio inválido ({_texto(bruto) or 'vacío'})"))
            continue
        if precio < 0:
            res.errores.append((n, f"{codigo}: precio negativo"))
            continue
        if precio == 0:
            res.avisos.append((n, f"{codigo}: precio en cero"))
        if col.iva is not None:
            codigo_iva = codigo_iva_desde(dato(col.iva))
            if codigo_iva is None:
                if _texto(dato(col.iva)) == "" and iva_por_defecto in catalogos.TARIFAS_IVA_VIGENTES:
                    codigo_iva = iva_por_defecto
                else:
                    res.errores.append((n, f"{codigo}: tarifa de IVA no válida o derogada "
                                           f"({_texto(dato(col.iva)) or 'vacía'})"))
                    continue
        else:
            codigo_iva = iva_por_defecto
        res.filas.append(FilaProducto(n, codigo, descripcion,
                                      precio_sin_iva(precio, codigo_iva, col.precio_incluye_iva),
                                      codigo_iva, precio))
    if not res.filas and not res.errores:
        raise ErrorImportacion("El Excel no tiene productos debajo de los títulos")
    return res


def comparar(db: Session, res: Resultado) -> Resultado:
    """Marca cada fila como nuevo, actualizar o igual según lo que ya está guardado."""
    codigos = [f.codigo for f in res.filas]
    existentes = {}
    for i in range(0, len(codigos), 500):
        for p in db.scalars(select(Producto).where(Producto.codigo.in_(codigos[i:i + 500]))):
            existentes[p.codigo] = p
    for f in res.filas:
        p = existentes.get(f.codigo)
        if p is None:
            f.accion = "nuevo"
        elif (p.descripcion, Decimal(p.precio), p.codigo_iva, p.activo) == \
                (f.descripcion, f.precio, f.codigo_iva, True):
            f.accion = "igual"
        else:
            f.accion = "actualizar"
    return res


def aplicar(db: Session, res: Resultado) -> Resultado:
    comparar(db, res)
    existentes = {p.codigo: p for p in db.scalars(
        select(Producto).where(Producto.codigo.in_([f.codigo for f in res.filas if f.accion == "actualizar"])))}
    for f in res.filas:
        if f.accion == "nuevo":
            db.add(Producto(codigo=f.codigo, descripcion=f.descripcion, precio=f.precio,
                            codigo_iva=f.codigo_iva, controla_stock=False, stock=Decimal("0")))
        elif f.accion == "actualizar":
            p = existentes[f.codigo]
            p.descripcion, p.precio, p.codigo_iva, p.activo = f.descripcion, f.precio, f.codigo_iva, True
    db.commit()
    return res


def importar_archivo(db: Session, contenido: bytes, iva_por_defecto: str | None,
                     solo_revisar: bool = False) -> Resultado:
    res = interpretar(contenido, iva_por_defecto)
    return comparar(db, res) if solo_revisar else aplicar(db, res)


if __name__ == "__main__":  # python -m facturacion.web.importar archivo.xlsx [--iva 15] [--aplicar]
    import argparse

    from .db import crear_motor, fabrica_sesiones

    ap = argparse.ArgumentParser(description="Importar productos desde Excel")
    ap.add_argument("archivo")
    ap.add_argument("--iva", help="Tarifa si el Excel no trae columna IVA: 0, 15, 5, noobjeto, exento")
    ap.add_argument("--aplicar", action="store_true", help="Guardar (sin esto solo muestra el resumen)")
    a = ap.parse_args()
    with open(a.archivo, "rb") as fh:
        datos = fh.read()
    with fabrica_sesiones(crear_motor())() as sesion:
        r = importar_archivo(sesion, datos, codigo_iva_desde(a.iva) if a.iva else None,
                             solo_revisar=not a.aplicar)
    print(f"Nuevos: {r.cuenta('nuevo')}  Actualizados: {r.cuenta('actualizar')}  "
          f"Sin cambios: {r.cuenta('igual')}  Con error: {len(r.errores)}")
    for n, m in r.errores + r.avisos:
        print(f"  fila {n}: {m}")
    print("Guardado." if a.aplicar else "Solo revisión: agrega --aplicar para guardar.")
