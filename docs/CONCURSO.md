# Materiales de entrega · Hackatón México 2026 (Bounty WordPress de pey)

---

## 1. Descripción del proyecto (≤ 500 palabras)

**Peaje 402** es un plugin de WordPress con backend serverless en AWS que permite a medios y creadores mexicanos cobrar en pesos, con CoDi a través de pey, a los agentes de IA compatibles que leen sus artículos. Las personas siguen leyendo gratis.

Cuando una persona abre un artículo, WordPress le entrega el HTML completo sin registro ni muro de pago. Cuando un agente compatible pide el mismo artículo en formato estructurado (`Accept: text/markdown` o `application/json`), el plugin responde `HTTP 402 Payment Required` con el precio en `crawler-price` y un esquema propio llamado `codi-prepaid`.

El dueño del agente fija sus topes: precio máximo por artículo, recarga, saldo máximo y gasto diario. Sin saldo en ese sitio, el backend manda **una sola** solicitud CoDi de $10 al celular del dueño. El dinero llega directo a la cuenta del editor, con la llave de pey de ese blog, cifrada con KMS. Cada sitio tiene su propio bolsillo: no hay una bolsa compartida entre editores.

Cuando pey confirma el pago (webhook firmado, verificado otra vez contra pey), el agente recibe un pase de un solo uso ligado a sitio, artículo y tope. Su llave maestra nunca viaja al blog. El plugin prepara el contenido, el backend cobra con una transacción atómica de DynamoDB y solo entonces se entrega el Markdown. Releer es gratis; un artículo más caro que el tope se rechaza sin gastar.

Esta versión se concentra en que el dinero sea correcto:

- Reserva atómica: 24 pedidos simultáneos producen 1 push, no 24.
- Máquina de estados explícita: un push ambiguo nunca se repite solo; un pago tardío verificado se abona una vez; un pago que no cabe en el saldo máximo queda como obligación pendiente en vez de perderse.
- El panel del editor separa CoDi recibido, consumido, disponible y pendiente. Nunca presenta $20 como ingreso cuando llegaron $10.

El entregable incluye:

- **Plugin** instalable por ZIP con puesta en marcha verificable, panel del editor (lecturas, relecturas, artículos más leídos, movimientos, comparación por periodo, cola de revisión), precio global, por artículo o gratis, vista previa agente/persona, bloque de Gutenberg para marcar el corte, acciones masivas y documento de descubrimiento (`/.well-known/peaje402.json`).
- **Backend** con CDK: el piloto productivo (API Gateway, Lambda Python 3.12, DynamoDB, KMS, SSM, sin rutas de simulación) y una demo pública con HTTPS en CloudFront.
- **Cliente** Python, CLI `peaje402` y servidor MCP (`peaje_precio`, `peaje_fetch`, `peaje_saldo`). Puede consultar el precio sin pagar y explica en qué gastó.
- **Demo** `/demo` sobre *Crónica Regia*, un medio ficticio de Monterrey: una caseta de peaje animada que reacciona a los eventos reales del backend, tres perspectivas (lector, agente, editor), prueba de contenido con huella del artículo, recibo descargable y experimentos.

Sobre x402: Peaje 402 usa HTTP 402 y se inspira en x402, pero su esquema es propio, liquida con CoDi en pesos y no usa blockchain. Solo cobra a agentes que aceptan pagar; la detección es heurística y cooperativa.

---

## 2. Guía de prueba para el jurado (≤ 1,000 palabras)

### Qué vas a comprobar

Un mismo artículo de un WordPress real es gratis para una persona y cuesta $5 MXN para un agente de IA con presupuesto controlado por su dueño. La demo siempre muestra **«Simulación · sin movimiento de dinero»**: la aprobación bancaria es simulada. El camino para el cobro real está en `docs/PILOTO.md`.

### Paso 1 · Abrir la demo

1. Abre la URL de la demo pública que aparece en la entrega (`https://<dominio>/demo`) o, en tu computadora, ejecuta `make demo` y abre `http://127.0.0.1:8400/demo`.
2. Arriba verás «PEAJE 402 · Las personas leen gratis. Los agentes de IA pagan en pesos con CoDi.», la caseta con dos carriles y el presupuesto: $10 de recarga, tope de $5 por artículo, artículos de $5, $5 y $8.
3. Opcional: **«Leer artículo como persona (gratis)»** abre el artículo A en WordPress. Carga completo, sin registro y sin CoDi.

### Paso 2 · Dar $10 al agente

1. Pulsa **«Dale $10 a un agente»**.
2. Mira la caseta: el auto «AGENTE IA» llega, WordPress le responde 402 y el celular muestra la solicitud CoDi de $10. Cada escena corresponde a un evento real del backend, no a un temporizador.
3. Puedes recargar la página: la solicitud sigue pendiente y no se manda otra.

### Paso 3 · Aprobar y ver el resultado

1. Pulsa **«Aprobar CoDi simulado»** (manda un webhook firmado al verificador normal del backend).
2. El cliente real del agente cumple el encargo «Compara dos planes de fin de semana en Monterrey… no pagues más de $5 por fuente»:
   - **Artículo A ($5):** pase de un solo uso, cobro atómico, Markdown. Saldo $5.
   - **Relectura de A:** gratis, sin otro CoDi. Saldo $5.
   - **Artículo C ($8):** rechazado por el tope de $5, sin gastar.
   - **Artículo B ($5):** cobrado del mismo saldo, sin otra aprobación. Saldo $0.
3. La barrera sube y el letrero muestra lo que llegó al editor. En la pestaña **Agente** está la comparación, la **prueba de contenido** de cada fuente (fragmento, URL, id del artículo y versión) y **«Descargar recibo (JSON)»**.

### Paso 4 · Lector, Editor y evidencia

1. Pestaña **Lector**: los tres artículos, gratis.
2. Pestaña **Editor**: **CoDi recibido $10**, **consumido por agentes $10**, **saldo disponible $0**, 2 lecturas cobradas y 1 relectura. Nunca $20.
3. **«Ver evidencia técnica»**: códigos HTTP y referencias de esa sesión, sin secretos.

### Experimentos (misma pantalla)

- **Recuperar recarga sin webhook:** «Volver a empezar» → «Dale $10 a un agente» → «Recuperar recarga sin webhook». El backend consulta a pey directamente.
- **Rechazo:** «Rechazar CoDi» y luego «Volver a intentar».
- **Presupuesto corto ($5, tope diario $5):** en «Prueba otro presupuesto». El agente compra una fuente y dice qué dato quedó pendiente sin inventarlo.
- **Agente sin permiso:** «Probar un agente con pase inventado». Recibe 402, no paga y no obtiene contenido.
- **Calculadora** en «Ver cómo funciona»: proyección hipotética de ingresos, marcada como tal.

### Para revisar el código

- `make demo` levanta todo en Docker; `make verify` corre PHPUnit, CDK synth, preflight y las pruebas.
- Descubrimiento: `curl https://<dominio>/.well-known/peaje402.json`.
- Cliente: `pip install -e ./agent`, luego `peaje402 precio <url>` (consulta sin pagar) y `peaje402 get <url> --max-price 5`.

---

## 3. Guion de video

Ver `docs/VIDEO.md` (≈ 2:30, con las escenas que necesitan una operación bancaria real marcadas).

---

## 4. Declaración de componentes previos y licencias (sección 9 de las reglas)

Todo el código fuente de este repositorio (`backend/`, `wordpress-plugin/`, `agent/`, `demo/`, `deploy/`, `e2e/`, `scripts/`) fue escrito para este proyecto durante el Hackatón México 2026. La base es una versión anterior del mismo proyecto (rama `gemini-neon-peaje402`, hecha con ayuda de Gemini) y la ilustración de la caseta se adaptó de una demo visual anterior del mismo proyecto; la versión final se desarrolló con Claude Opus 5.5. No se copió código ni se compartieron credenciales, recursos ni repositorios con Clabe402, Tarjetitas ni Monetta.

### Conocimiento y especificaciones previas declaradas
- **Patrón de integración con pey:** la estructura de endpoints (`POST /codi/pn`, `GET /transaction/{id}`) y webhooks Standard Webhooks (`codi.pn.payment_received`) se consultó directamente de la documentación pública de pey (`https://docs.pey.mx/openapi.json`) y del conocimiento previo del autor trabajando con pey en Clabe402 (reimplementado íntegramente en Python y PHP).
- **Estándares públicos:** HTTP 402, esquema propio `codi-prepaid` inspirado en x402 v2 (`PAYMENT-REQUIRED`), cabeceras `crawler-price` / `crawler-max-price` / `crawler-charged`, Standard Webhooks y Model Context Protocol (MCP).

### Licencias por componente

| Componente | Ruta | Licencia | Notas |
|---|---|---|---|
| Plugin de WordPress | `wordpress-plugin/peaje-402/` | **GPL-2.0-or-later** | Requerida por el ecosistema WordPress; sin dependencias externas en producción. |
| Cliente Python / CLI / MCP | `agent/` | **MIT** | Declarada en `agent/pyproject.toml`. |
| Backend serverless e IaC CDK | `backend/` | **MIT** (código del proyecto) | Dependencias de terceros: `aws-cdk-lib` (Apache-2.0), `constructs` (Apache-2.0), `boto3` (Apache-2.0), `moto` (Apache-2.0, solo pruebas), `pytest` (MIT, solo pruebas). |
| Demostración interactiva y scripts | `demo/`, `scripts/`, `e2e/` | **MIT** | Dependencias de prueba: `mcp` (MIT), `playwright` (Apache-2.0, solo verificación local). |
| Contenedores (local y demo pública) | `docker-compose.demo.yml`, `deploy/cloud-demo/` | Imágenes oficiales bajo sus propias licencias | `wordpress:php8.3-apache`, `wordpress:cli-php8.3`, `mariadb:11.4`, `amazon/dynamodb-local`, `python:3.12-slim`, `nginx:1.27-alpine`. |

---

## 5. Modelo de saldo por sitio, límites y decisiones abiertas

- **Bolsillos separados por sitio:** cada editor usa su propia llave de pey y recibe el pago CoDi directamente en su propia CLABE. El saldo prepagado de un agente en el Sitio A no se transfiere al Sitio B, evitando una bolsa compartida entre distintos comercios.
- **Cuatro límites independientes:**
  1. `max_article`: precio máximo que el agente acepta pagar por un artículo (`$0.00` bloquea todo artículo de pago).
  2. `max_topup` (`pocket`): monto máximo por cada recarga CoDi individual.
  3. `max_balance`: saldo acumulado máximo permitido dentro del bolsillo de un sitio.
  4. `daily_cap`: gasto máximo diario acumulado por el agente en todos los artículos y sitios.
- **Decisiones operativas pendientes para operación comercial fuera del piloto:**
  - **Devoluciones de saldo no consumido:** pey no expone reembolsos salientes por API; hoy cualquier devolución de remanente corresponde directamente al editor titular de la CLABE según los términos de su sitio.
  - **Cierre o desconexión de un blog:** definir ventana de aviso previo al lector/agente y política de liquidación o caducidad del saldo sobrante por parte del editor.
  - **Aprobaciones tardías:** el backend soporta conciliación idempotente de pagos confirmados después del vencimiento local (`POST /agents/request/{id}/reconcile` o webhook tardío), acreditando exactamente una vez o marcando `NEEDS_REVIEW` si excede el tope de saldo o presenta discrepancias.
  - **Clasificación jurídica:** validar con asesoría legal/regulatoria y mediante consulta a `legal@pey.mx` el tratamiento aplicable al saldo editorial prepagado en operación comercial a gran escala.
