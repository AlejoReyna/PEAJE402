# Peaje 402

Plugin de WordPress y backend serverless en AWS que permite cobrar en pesos mexicanos (con CoDi vía pey) a agentes de IA compatibles que consumen artículos estructurados, mientras las personas siguen leyendo gratis.

> **Estado:** demo local reproducible con WordPress real (`make demo`), 149 pruebas Python y 33 de PHPUnit pasan, y las dos pilas CDK (piloto productivo y demo pública) sintetizan. **No se ha desplegado nada ni se ha hecho un cobro CoDi real**; los pasos están en [docs/DEPLOY.md](docs/DEPLOY.md) y [docs/PILOTO.md](docs/PILOTO.md).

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
- **`backend/`** (`MIT`): AWS CDK con dos pilas: `Peaje402Piloto` (API Gateway HTTP, Lambda Python 3.12, DynamoDB, KMS, SSM) y `Peaje402DemoPublica` (CloudFront + EC2 con la demo). Reserva atómica de recargas (una sola activa por agente y sitio) y máquina de estados explícita; ver [docs/ARQUITECTURA.md](docs/ARQUITECTURA.md). Verifica webhooks Standard Webhooks sobre bytes originales y consultas de respaldo `GET /transaction/{id}` exigiendo importe exacto en centavos enteros, moneda `MXN`, método `CODI`, transacción y sitio. Emite pases efímeros revocables `pk_grant_` y ejecuta abonos, cobros, relecturas y topes de forma atómica.
- **`agent/`** (`MIT`): biblioteca Python, CLI `peaje402` (`init`, `precio`, `get`, `saldo`, `mcp`) y servidor MCP (`peaje_precio`, `peaje_fetch` y `peaje_saldo`). Exige HTTPS fuera del entorno local aislado, valida destinos y redirecciones contra orígenes/sitios permitidos y nunca envía la llave maestra `pk_agent_` a blogs externos.
- **`demo/`** (`MIT`): aplicación interactiva `/demo` con la caseta de peaje animada por eventos reales, sesiones aisladas, tres perspectivas sincronizadas (Lector, Agente y Editor), extracción determinista desde el Markdown real (sin llaves externas), recibo descargable y evidencia técnica.

## Probarlo en local en un solo comando (WordPress real + /demo)

No necesitas AWS, pey ni llaves de IA. Requiere Docker y Python 3.12:

```bash
make demo
```

Esto empaqueta `dist/peaje-402.zip`, levanta MariaDB, DynamoDB Local, backend local y **WordPress real**, instala ese ZIP, siembra 3 artículos ficticios de Monterrey (*Crónica Regia*: `$5`, `$5` y `$8`) y abre:

- **Demo interactiva del jurado:** `http://127.0.0.1:8400/demo`
- **WordPress real:** `http://127.0.0.1:8401/`
- **Panel del editor en WordPress:** `http://127.0.0.1:8401/wp-admin/admin.php?page=peaje402`

Otros comandos útiles:

```bash
make verify      # Empaqueta ZIP, corre PHPUnit, CDK synth, preflight, toda la suite Python y la revisión en navegador
make visual      # Revisión en navegador: 5 tamaños x 2 vueltas, con capturas en evidencia/capturas/ (requiere Playwright)
make package     # Genera dist/peaje-402.zip y dist/peaje-402.zip.sha256
make preflight   # Valida ZIP, ambas plantillas CDK y seguridad sin desplegar ni cobrar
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

## Documentación

- [docs/ENTREGA.md](docs/ENTREGA.md): qué se entrega, estado de cada requisito y pasos que faltan.
- [docs/CONCURSO.md](docs/CONCURSO.md): descripción, guía para el jurado, componentes previos y licencias.
- [docs/ARQUITECTURA.md](docs/ARQUITECTURA.md): diagrama, flujo del dinero y máquina de estados.
- [docs/SEGURIDAD.md](docs/SEGURIDAD.md): modelo de amenazas y límites honestos.
- [docs/DEPLOY.md](docs/DEPLOY.md): despliegue con CDK de las dos pilas y costos.
- [docs/PILOTO.md](docs/PILOTO.md): primer cobro CoDi real de $10, paso a paso.
- [docs/RESULTADOS.md](docs/RESULTADOS.md): pruebas, antes y después.
- [docs/VIDEO.md](docs/VIDEO.md): guion del video.

## Límites conocidos

- La detección por cabeceras (`User-Agent`, `Accept`) es heurística y cooperativa: cobra a agentes que aceptan pagar, no detiene bots que se hacen pasar por navegador. No hay evidencia de que bots comerciales paguen con este esquema; un caché de página completa mal configurado puede mezclar respuestas si ignora `Vary: User-Agent, Accept, Authorization`.
- En artículos con precio, los feeds RSS y la API REST de WordPress entregan solo un resumen breve.
- La demo pública usa pey simulado y DynamoDB Local dentro de la instancia; el backend serverless real es el del piloto.
- El paquete `peaje402` no está publicado en PyPI; se instala localmente desde este repositorio (`pip install -e "agent[mcp]"`).
- El webhook de pey se registra manualmente en el portal de pey usando la URL que muestra el asistente del plugin.
- Los reembolsos de saldo no consumido en un sitio dependen de la política del editor titular de la CLABE (pey no ofrece pagos salientes por API).

## Licencias

- Plugin de WordPress (`wordpress-plugin/peaje-402/`): **GPL-2.0-or-later**.
- Backend, cliente Python/MCP y demostración (`backend/`, `agent/`, `demo/`): **MIT**.
- Detalle completo y componentes de terceros en [docs/CONCURSO.md](docs/CONCURSO.md).
