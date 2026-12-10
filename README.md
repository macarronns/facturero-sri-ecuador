# Facturero SRI Ecuador

Programa libre para emitir **facturas electrónicas autorizadas por el SRI de Ecuador**
y llevar las cuentas básicas de un negocio pequeño: clientes, productos e inventario,
compras y gastos, cobros y un panel con gráficos. Está hecho en Python con FastAPI
y funciona en tu propia computadora, sin pagar mensualidades.

> **Aviso importante.** Este programa se entrega "tal cual", sin garantía de ningún
> tipo (ver [LICENSE](LICENSE)). Lo usas **bajo tu propia responsabilidad**. Tú eres
> responsable ante el SRI de los comprobantes que emitas. Pruébalo primero en el
> **ambiente de pruebas** y revisa las facturas antes de pasar a producción. No
> reemplaza la asesoría de un contador.

## Qué hace

- Genera la factura en XML (versión 1.1.0, ficha técnica offline del SRI v2.34),
  calcula la clave de acceso, la firma con XAdES-BES usando tu firma electrónica
  `.p12`, la envía al SRI y consulta la autorización.
- Valida los datos: cédula/RUC, consumidor final (máximo USD 50), pagos que cuadran
  con el total, propina hasta el 10 %.
- Solo acepta tarifas de IVA vigentes: 0 %, 15 %, 5 %, no objeto, exento y diferenciado.
- Numera con secuencial propio por establecimiento y punto de emisión.
- Si el SRI devuelve la factura, permite corregirla y reenviarla con la misma clave.
  Si no hay internet, queda pendiente y se reintenta.
- Genera el RIDE (la factura en PDF) con código de barras.
- Envía por correo el XML autorizado y el RIDE al cliente (opcional).
- Pantallas web con usuario y contraseña, clientes, productos con control de stock
  (nunca negativo), importación de productos desde Excel, compras y gastos (subiendo
  los XML que te emiten tus proveedores), cobros y panel de ingresos y egresos.

## Qué falta

- Validar contra el XSD oficial del SRI antes de enviar.
- Notas de crédito, retenciones y demás comprobantes.
- Contabilidad completa (plan de cuentas, asientos, estados financieros).
- Instrucciones para instalarlo en un servidor con HTTPS.

## Lo que necesitas antes de empezar

1. **RUC** activo en el SRI.
2. **Firma electrónica en archivo `.p12`** (no sirve la firma en token USB). Se compra
   a una entidad de certificación acreditada en Ecuador, por ejemplo el
   [Banco Central del Ecuador](https://www.gob.ec/bce/tramites/emision-renovacion-certificados-digitales-firma-electronica)
   u otra entidad acreditada por ARCOTEL. Pide el formato "archivo" (.p12) y guarda
   bien su clave.
3. **Habilitar el ambiente de pruebas** en el SRI: en SRI en línea, opción de
   Facturación electrónica, solicita la autorización del ambiente de pruebas
   ([trámite en gob.ec](https://www.gob.ec/sri/tramites/autorizacion-ambientes-pruebas-comprobantes-electronicos)).
   Cuando todo funcione, solicita el
   [ambiente de producción](https://www.gob.ec/sri/tramites/autorizacion-ambientes-produccion-comprobantes-electronicos).
4. **Python 3.11 o más nuevo.**

## Instalación

### macOS

```bash
# Si no tienes Homebrew: https://brew.sh
brew install python@3.12 git
git clone https://github.com/<usuario>/<repositorio>.git facturero
cd facturero
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest        # comprueba que todo funciona
```

### Windows

1. Instala Python desde [python.org](https://www.python.org/downloads/) y marca
   **"Add Python to PATH"** durante la instalación. Instala también
   [Git](https://git-scm.com/download/win) (o descarga el repositorio en ZIP desde
   el botón **Code → Download ZIP** y descomprímelo).
2. Abre **PowerShell** en la carpeta del proyecto y escribe:

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python -m pytest
```

Si PowerShell no deja activar el entorno, ejecuta una vez
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

### Linux (Ubuntu/Debian)

```bash
sudo apt install python3 python3-venv git
git clone https://github.com/<usuario>/<repositorio>.git facturero
cd facturero
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest
```

## Configuración

1. Copia `emisor.example.json` como `emisor.json` y pon **tus** datos tal como
   aparecen en tu RUC (razón social, dirección, establecimiento, punto de emisión,
   obligado a llevar contabilidad, etc.). Deja `"ambiente": "1"` (pruebas) hasta
   que estés seguro; `"2"` es producción.
2. Copia `.env.example` como `.env` y pon la ruta de tu archivo `.p12` y su clave.
   Si quieres enviar facturas por correo, completa también los datos de correo
   (con Gmail necesitas una "contraseña de aplicación", no tu contraseña normal).
3. **Nunca subas** `emisor.json`, `.env`, tu `.p12` ni la base de datos a internet.
   El archivo `.gitignore` ya los excluye.

Algunos `.p12` (por ejemplo los del Banco Central) traen dos certificados, uno de
cifrado y otro de firma. El programa elige solo el de firma; si usas otro programa
y el SRI responde "error 39", suele ser por esto.

## Uso

```bash
source .venv/bin/activate          # Windows: .venv\Scripts\Activate.ps1
uvicorn facturacion.app:app
```

Abre http://127.0.0.1:8000 en el navegador. La primera vez te pide crear tu usuario
y contraseña (mínimo 10 caracteres). Para cerrarlo, vuelve a la terminal y pulsa
`Control + C`.

### Pantallas

- **Inicio**: últimas facturas y productos con poco stock.
- **Clientes**: solo los datos que pide el SRI (tipo y número de
  identificación, nombre o razón social, dirección) y el correo para enviarle
  la factura. Archivar oculta al cliente sin tocar sus facturas.
- **Productos**: código, descripción, precio sin IVA y tarifa de IVA vigente.
  Si activas "Controlar inventario", nunca se puede vender ni ajustar por
  debajo de cero. Cada entrada o salida queda registrada.
- **Nueva factura**: eliges cliente (o consumidor final) y productos; los
  totales se calculan mientras escribes. Al emitir se numera, se firma, se
  envía al SRI y, si se autoriza, se descuenta el stock y se envía el correo.
  Si el SRI la rechaza más tarde, las unidades vuelven al inventario.
- **Factura**: estado, PDF (RIDE), XML, reenviar correo y consultar al SRI.
  No hay botón de anular: la anulación se hace en el portal del SRI.
- **Usuarios**: crear otros usuarios y cambiar tu contraseña.

### API

La misma funcionalidad está en `/api` (requiere haber iniciado sesión).
La documentación interactiva está en http://127.0.0.1:8000/api/docs.

| Método | Ruta | Qué hace |
| --- | --- | --- |
| POST | `/api/facturas/calcular` | Calcula totales sin numerar ni enviar |
| POST | `/api/facturas` | Emite, firma, envía y consulta autorización |
| GET | `/api/facturas` | Lista las últimas facturas |
| GET | `/api/facturas/{clave}` | Estado de una factura |
| GET | `/api/facturas/{clave}/xml` | Descarga el XML autorizado o firmado |
| GET | `/api/facturas/{clave}/ride` | Descarga el RIDE en PDF |
| POST | `/api/facturas/{clave}/correo` | Envía o reenvía la factura por correo |
| POST | `/api/facturas/{clave}/reintentar` | Reenvía una pendiente o en proceso |
| PUT | `/api/facturas/{clave}` | Corrige una devuelta o no autorizada |

### API

La misma funcionalidad está en `/api` (requiere haber iniciado sesión). La
documentación interactiva está en http://127.0.0.1:8000/api/docs.

### Llevarlo a un servidor (más adelante)

- `FE_DB_URL=postgresql+psycopg://...` para usar PostgreSQL en vez de SQLite.
- `FE_SECRET_KEY` con una clave larga y aleatoria para las sesiones.
- `FE_COOKIE_SEGURA=1` cuando el sitio tenga HTTPS.

## Seguridad

Las contraseñas de usuario se guardan cifradas (scrypt) y todos los formularios
llevan protección CSRF. La clave de tu firma solo vive en tu `.env`, en tu
computadora.

## Compras, gastos y panel

- **Compras y gastos** (`/compras`): sube los XML de las facturas que te emitieron tus proveedores
  (SRI en línea → Facturación electrónica → Comprobantes electrónicos recibidos), uno, varios o un .zip.
  Se revisan antes de registrar: detecta repetidas, facturas que no están a tu nombre y ventas propias.
  Los gastos sin factura (sueldos, IESS, arriendo a persona natural) se registran a mano.
- **Panel** (`/panel`): ingresos vs. egresos por mes (sin IVA), ventas mensuales, productos más vendidos,
  mejores clientes, egresos por categoría y facturas por cobrar. Toca un mes para ver solo ese mes.
  Solo cuentan las facturas AUTORIZADAS. Una factura emitida con plazo de pago queda "por cobrar"
  hasta que la marques como cobrada.
- Los gráficos usan Chart.js 4.4.1 (MIT), incluido en `facturacion/web/estaticos/` para que funcione sin internet.

## Contribuir

Se aceptan mejoras. Antes de enviar cambios, corre `python -m pytest` y asegúrate
de no incluir datos reales (RUC, cédulas, nombres, facturas, bases de datos,
firmas o claves).

## Licencia

[MIT](LICENSE). Incluye Chart.js 4.4.1 (también MIT).
