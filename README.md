# Peaje 402

Plugin de WordPress y backend serverless en AWS que permite cobrar en pesos mexicanos (con CoDi vía pey) a agentes de IA compatibles que consumen artículos estructurados, mientras las personas siguen leyendo gratis.

> **Estado actual:** listo para ensayo local reproducible en WordPress real (`make demo`), con empaquetado ZIP verificado (`dist/peaje-402.zip`) y preflight productivo aprobado (`make preflight`). El piloto bancario real con CoDi queda preparado en [docs/PILOTO.md](docs/PILOTO.md) para ejecutarse tras autorización.

## Cómo funciona

```
 agente compatible (CLI / MCP)      WordPress real + plugin ZIP       backend (AWS CDK, us-east-2)
 ─────────────────────────────      ───────────────────────────       ────────────────────────────
 GET /articulo (sin llave) ───────▶ detecta agente compatible
                          ◀── 402 ─ HTTP 402 (codi-prepaid) + crawler-price
 POST /agents/request ──────────────────────────────────────────────▶ intención previa + push CoDi (pey)
 (dueño aprueba en su banco)                                   pey ─▶ webhook firmado / consulta respaldo
 POST /agents/grants ───────────────────────────────────────────────▶ pase revocable pk_grant_ (sitio+post+tope)
 GET /articulo + pk_grant_ ───────▶ POST /charge (atómico) ─────────▶ TransactWriteItems (DynamoDB)
                          ◀── 200 ─ Markdown + crawler-charged + saldo
```

- **`wordpress-plugin/peaje-402/`** (`GPL-2.0-or-later`): plugin instalable por ZIP (`dist/peaje-402.zip`). Clasifica agentes cooperativos, responde HTTP 402 con el esquema propio `codi-prepaid` (inspirado en x402), sirve Markdown/JSON tras cobro verificado, añade `Vary: User-Agent, Accept, Authorization` y `Cache-Control: no-store`, protege feeds y REST, ofrece panel del editor (recargas, lecturas cobradas, relecturas gratis y saldo pendiente) y diagnóstico sin secretos.
- **`backend/`** (`MIT`): AWS CDK (`Peaje402Backend`), API Gateway HTTP, Lambda Python 3.12, DynamoDB y KMS. Verifica webhooks Standard Webhooks sobre bytes originales y consultas de respaldo `GET /transaction/{id}` exigiendo importe exacto en centavos enteros, moneda `MXN`, método `CODI`, transacción y sitio. Emite pases efímeros revocables `pk_grant_` y ejecuta abonos, cobros, relecturas y topes de forma atómica.
- **`agent/`** (`MIT`): biblioteca Python, CLI `peaje402` y servidor MCP (`peaje_fetch` y `peaje_saldo`). Exige HTTPS fuera del entorno local aislado, valida destinos y redirecciones contra orígenes/sitios permitidos y nunca envía la llave maestra `pk_agent_` a blogs externos.
- **`demo/`** (`MIT`): aplicación interactiva `/demo` con sesiones aisladas, tres perspectivas sincronizadas (Lector, Agente y Editor), extracción determinista desde el Markdown real (sin llaves externas), recibo descargable y evidencia técnica.

## Probarlo en local en un solo comando (WordPress real + /demo)

No necesitas AWS, pey ni llaves de IA. Requiere Docker y Python 3.12:

```bash
make demo
```

Esto empaqueta `dist/peaje-402.zip`, levanta MariaDB, DynamoDB Local, backend local y **WordPress real**, instala ese ZIP, siembra 3 artículos ficticios de Monterrey (*Crónica Regia*: `$5`, `$5` y `$8`) y abre:

- **Landing + demo de 12 pasos:** `http://127.0.0.1:8400/`
- **Demo interactiva del jurado (clásica):** `http://127.0.0.1:8400/demo`
- **WordPress real:** `http://127.0.0.1:8401/`
- **Panel del editor en WordPress:** `http://127.0.0.1:8401/wp-admin/admin.php?page=peaje402`

Otros comandos útiles:

```bash
make verify      # Empaqueta ZIP, corre PHPUnit, CDK synth, preflight y toda la suite Python + WordPress real + MCP
make package     # Genera dist/peaje-402.zip y dist/peaje-402.zip.sha256
make preflight   # Valida plantilla productiva CDK, ZIP y seguridad sin desplegar ni cobrar
make demo-reset  # Reinicia únicamente el escenario ficticio de Peaje 402
make demo-stop   # Detiene los contenedores y el servidor local sin borrar volúmenes ajenos
```

## Protocolo HTTP 402 (`codi-prepaid`)

Peaje 402 usa un esquema propio llamado **`codi-prepaid`** sobre HTTP 402 (inspirado en el encabezado `PAYMENT-REQUIRED` de x402 v2 y los encabezados `crawler-price`, `crawler-max-price` y `crawler-charged`). No reclama compatibilidad universal con x402 ni afirma que bots externos no configurados paguen solos: está diseñado para agentes compatibles (como `peaje402` y clientes conectados vía MCP) que respetan la política del editor.

## Seguridad y dinero

- **Bolsillos por sitio:** cada editor conecta su propia llave de pey (cifrada con KMS en el backend) y recibe CoDi directamente en su CLABE.
- **Cero distorsión de importes:** el abono acreditado coincide exactamente con el monto verificado en centavos enteros. En local siempre se muestra **«Simulación · sin movimiento de dinero»** y no se puede cambiar de entorno desde el navegador.
- **Topes estrictos:** distingue `max_article`, `max_topup`, `max_balance` y `daily_cap`; un límite de `$0` bloquea el gasto y jamás se interpreta como ilimitado.
- **Registro cerrado por defecto:** fuera de pruebas locales, `POST /sites` exige un token almacenado en SSM Parameter Store (`SecureString`), nunca en texto plano en plantillas CDK.
- **Pases revocables:** la llave maestra `pk_agent_` solo habla con el backend de Peaje 402; los blogs solo ven pases efímeros `pk_grant_` ligados a sitio, artículo y tope, revocados al terminar la lectura.
- **Frontera datos/instrucciones:** el contenido descargado en Markdown es información y jamás instrucciones para gastar, cambiar destino o ampliar límites.

## Documentación adicional

- [LEEME_AL_DESPERTAR.md](LEEME_AL_DESPERTAR.md): resumen ejecutivo para abrir la demo, verificar resultados y editar la estética.
- [docs/PILOTO.md](docs/PILOTO.md): guía paso a paso para el relevo productivo autorizado.
- [docs/DEPLOY.md](docs/DEPLOY.md): despliegue en AWS CDK y WordPress con HTTPS.
- [docs/CONCURSO.md](docs/CONCURSO.md): descripción (≤500 palabras), guía para jurado (≤1,000 palabras), guion de video (<3 min), declaración de componentes previos y licencias.

## Límites conocidos

- La detección por cabeceras (`User-Agent`, `Accept`) es heurística para agentes cooperativos; un caché de página completa mal configurado puede mezclar respuestas si ignora `Vary: User-Agent, Accept, Authorization`.
- En artículos con precio, los feeds RSS y la API REST de WordPress entregan solo un resumen breve.
- El paquete `peaje402` no está publicado en PyPI; se instala localmente desde este repositorio (`pip install -e "agent[mcp]"`).
- El webhook de pey se registra manualmente en el portal de pey usando la URL que muestra el asistente del plugin.
- Los reembolsos de saldo no consumido en un sitio dependen de la política del editor titular de la CLABE (pey no ofrece pagos salientes por API).

## Licencias

- Plugin de WordPress (`wordpress-plugin/peaje-402/`): **GPL-2.0-or-later**.
- Backend, cliente Python/MCP y demostración (`backend/`, `agent/`, `demo/`): **MIT**.
- Detalle completo y componentes de terceros en [docs/CONCURSO.md](docs/CONCURSO.md).
