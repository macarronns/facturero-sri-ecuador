"""Persistencia mínima en SQLite: secuenciales y facturas emitidas."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime

ESQUEMA = """
CREATE TABLE IF NOT EXISTS secuenciales (
    estab TEXT NOT NULL, pto_emi TEXT NOT NULL, ultimo INTEGER NOT NULL,
    PRIMARY KEY (estab, pto_emi)
);
CREATE TABLE IF NOT EXISTS facturas (
    clave_acceso TEXT PRIMARY KEY,
    estab TEXT NOT NULL, pto_emi TEXT NOT NULL, secuencial TEXT NOT NULL,
    fecha_emision TEXT NOT NULL,
    identificacion_comprador TEXT NOT NULL,
    importe_total TEXT NOT NULL,
    estado TEXT NOT NULL,
    xml_firmado BLOB NOT NULL,
    xml_autorizado TEXT,
    numero_autorizacion TEXT,
    fecha_autorizacion TEXT,
    mensajes TEXT NOT NULL DEFAULT '[]',
    creado TEXT NOT NULL, actualizado TEXT NOT NULL,
    UNIQUE (estab, pto_emi, secuencial)
);
"""


class Almacen:
    def __init__(self, ruta: str):
        self.con = sqlite3.connect(ruta, check_same_thread=False, isolation_level=None)
        self.con.row_factory = sqlite3.Row
        self.con.executescript(ESQUEMA)
        columnas = {f["name"] for f in self.con.execute("PRAGMA table_info(facturas)")}
        if "correo" not in columnas:
            # Estado del envío al cliente: ENVIADO <fecha>, SIN CORREO o ERROR <detalle>
            self.con.execute("ALTER TABLE facturas ADD COLUMN correo TEXT")

    @contextmanager
    def _tx(self):
        self.con.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.con.execute("COMMIT")
        except Exception:
            self.con.execute("ROLLBACK")
            raise

    def siguiente_secuencial(self, estab: str, pto_emi: str) -> str:
        with self._tx():
            fila = self.con.execute(
                "SELECT ultimo FROM secuenciales WHERE estab=? AND pto_emi=?", (estab, pto_emi)
            ).fetchone()
            nuevo = (fila["ultimo"] if fila else 0) + 1
            self.con.execute(
                "INSERT INTO secuenciales VALUES (?,?,?) "
                "ON CONFLICT(estab, pto_emi) DO UPDATE SET ultimo=excluded.ultimo",
                (estab, pto_emi, nuevo),
            )
        return f"{nuevo:09d}"

    def fijar_ultimo_secuencial(self, estab: str, pto_emi: str, ultimo: int) -> None:
        """Para continuar la numeración de un sistema anterior."""
        self.con.execute(
            "INSERT INTO secuenciales VALUES (?,?,?) "
            "ON CONFLICT(estab, pto_emi) DO UPDATE SET ultimo=excluded.ultimo",
            (estab, pto_emi, ultimo),
        )

    def guardar(self, **campos) -> None:
        ahora = datetime.now().isoformat(timespec="seconds")
        campos.setdefault("mensajes", "[]")
        campos["creado"] = campos["actualizado"] = ahora
        columnas = ", ".join(campos)
        marcas = ", ".join("?" for _ in campos)
        self.con.execute(f"INSERT INTO facturas ({columnas}) VALUES ({marcas})", tuple(campos.values()))

    def actualizar(self, clave_acceso: str, **campos) -> None:
        if "mensajes" in campos and not isinstance(campos["mensajes"], str):
            campos["mensajes"] = json.dumps(campos["mensajes"], ensure_ascii=False)
        campos["actualizado"] = datetime.now().isoformat(timespec="seconds")
        sets = ", ".join(f"{k}=?" for k in campos)
        self.con.execute(
            f"UPDATE facturas SET {sets} WHERE clave_acceso=?", (*campos.values(), clave_acceso)
        )

    def obtener(self, clave_acceso: str) -> dict | None:
        fila = self.con.execute(
            "SELECT * FROM facturas WHERE clave_acceso=?", (clave_acceso,)
        ).fetchone()
        return dict(fila) if fila else None

    def listar(self, limite: int = 50) -> list[dict]:
        filas = self.con.execute(
            "SELECT clave_acceso, estab, pto_emi, secuencial, fecha_emision, "
            "identificacion_comprador, importe_total, estado, numero_autorizacion, correo "
            "FROM facturas ORDER BY creado DESC, secuencial DESC LIMIT ?", (limite,)
        ).fetchall()
        return [dict(f) for f in filas]

    def para_reportes(self, desde: str | None = None, hasta: str | None = None) -> list[dict]:
        """Facturas con su XML para el panel. Fechas ISO (AAAA-MM-DD), ambas incluidas."""
        sql = ("SELECT clave_acceso, estab, pto_emi, secuencial, fecha_emision, "
               "identificacion_comprador, importe_total, estado, xml_firmado FROM facturas WHERE 1=1")
        args: list = []
        if desde:
            sql += " AND fecha_emision >= ?"
            args.append(desde)
        if hasta:
            sql += " AND fecha_emision <= ?"
            args.append(hasta)
        return [dict(f) for f in self.con.execute(sql + " ORDER BY fecha_emision", args).fetchall()]
