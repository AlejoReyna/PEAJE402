# Materiales de entrega · Hackatón México 2026 (Bounty WordPress de pey)

---

## 1. Descripción del proyecto (≤ 500 palabras)

**Si la IA se queda con la visita, ¿cómo cobra quien publicó la información?**

Antes, para comparar dos planes en Monterrey, abrías dos artículos. Hoy puedes pedirle la comparación a un agente y quedarte en el chat. El medio hizo el trabajo y quizá nunca reciba tu visita.

[Pay Per Crawl de Cloudflare](https://blog.cloudflare.com/introducing-pay-per-crawl/) ya permite a los editores anunciar un precio de acceso a rastreadores de IA. **Peaje 402** explora qué pasa cuando quien consulta es un agente que trabaja por encargo y tiene un presupuesto en pesos mexicanos.

«Investiga por mí. Tienes diez pesos para este medio y puedes gastar hasta cinco por fuente». El editor fija precios desde WordPress. La persona autoriza una recarga CoDi vía pey. El agente compatible decide qué puede comprar y entrega una comparación con su recibo. El sitio sigue abierto para los lectores.

Cuando una persona abre un artículo de WordPress, recibe el HTML completo sin cargo, sin inicio de sesión y sin notificaciones bancarias. Cuando un agente de IA compatible solicita el mismo artículo en formato estructurado (`Accept: text/markdown` o `application/json`), el plugin responde `HTTP 402 Payment Required` usando el esquema propio `codi-prepaid` (inspirado en x402) junto con el encabezado `crawler-price`, anunciando el precio exacto del artículo y el sitio receptor.

El dueño del agente fija sus propios límites (tope por artículo, máximo por recarga, saldo acumulado máximo y tope diario) y recarga un bolsillo prepagado exclusivo para ese sitio mediante un único push CoDi vía pey, que deposita directamente en la CLABE del editor usando la llave de pey de ese blog. No existe custodia compartida entre editores: cada sitio tiene su propio bolsillo y su propia llave cifrada con KMS.

Una vez confirmado el abono —ya sea por webhook firmado con Standard Webhooks o mediante consulta de respaldo a `GET /transaction/{id}`— el agente solicita un pase efímero y revocable (`pk_grant_`) vinculado al sitio, artículo y tope, sin enviar jamás su llave maestra a blogs externos. Cada lectura se descuenta de forma atómica con `TransactWriteItems` en DynamoDB, las relecturas del mismo artículo cuestan `$0.00` incluso con saldo cero, y cualquier artículo que exceda el tope configurado se rechaza antes de recargar o gastar.

El entregable incluye:
- Plugin de WordPress instalable por ZIP (`dist/peaje-402.zip`) con asistente de 3 pasos, panel del editor, diagnóstico de conexión sin secretos, precios por artículo y cabeceras anti-caché (`Vary` y `Cache-Control: no-store`).
- Backend en AWS CDK + Lambda Python + API Gateway + DynamoDB + KMS con validación estricta de importes en centavos enteros, intención previa al push, conciliación de pagos tardíos y protección contra cobros o abonos duplicados.
- Cliente Python, CLI `peaje402` y servidor MCP real (`peaje_fetch` y `peaje_saldo`), además de una demostración interactiva (`/demo`) sobre un medio local ficticio de Monterrey (*Crónica Regia*) donde el jurado puede comprobar las tres perspectivas sincronizadas (lector, agente y editor) sin instalar nada.

---

## 2. Guía de prueba para el jurado (≤ 1,000 palabras)

### Qué vas a comprobar en menos de 60 segundos

Verás cómo un mismo artículo en un WordPress real es gratuito para una persona y cuesta `$5.00 MXN` para un agente de IA compatible con presupuesto controlado por su dueño. En este entorno local la aprobación bancaria está claramente marcada como **«Simulación · sin movimiento de dinero»** (el camino técnico para el cobro productivo real con pey está en `docs/PILOTO.md`).

### Paso 1 · Abrir la demostración (sin login ni terminal)

1. Abre `http://127.0.0.1:8400/demo` (si aún no está corriendo localmente, ejecuta `make demo` desde la raíz del repositorio).
2. Arriba verás siempre el indicador **«Simulación · sin movimiento de dinero»**, el presupuesto (`$10.00`), el tope por artículo (`$5.00`), los precios de los tres artículos ficticios de *Crónica Regia* (`$5 / $5 / $8`) y el saldo actual (`$0.00`).
3. Opcional: pulsa **«Leer artículo como persona (gratis)»** para abrir el Artículo A en el WordPress real (`http://127.0.0.1:8401`). Comprobarás que el texto completo carga en HTML sin login, sin tarjeta ni push CoDi.

### Paso 2 · Dar presupuesto al agente y observar el HTTP 402

1. Pulsa **«Dale $10 al agente»**.
2. El sistema ejecuta peticiones reales contra el WordPress instalado con `dist/peaje-402.zip`:
   - Verifica la vista humana gratuita (`HTTP 200`, `$0.00`).
   - Pide el Artículo A como agente compatible y recibe **`HTTP 402 Payment Required`** (`crawler-price: 5.00`, esquema `codi-prepaid`).
   - Crea una solicitud de recarga CoDi simulada de `$10.00 MXN` (el saldo sigue en `$0.00` hasta aprobar).
3. Puedes recargar la página del navegador en este punto: la sesión aislada conserva la solicitud pendiente sin generar un segundo push.

### Paso 3 · Aprobar CoDi simulado y revisar la comparación

1. Pulsa **«Aprobar CoDi simulado»** (envía un webhook firmado Standard Webhooks a través del verificador normal del backend).
2. Sin temporizadores falsos, el cliente real del agente ejecuta el encargo (*«Compara dos planes de fin de semana en Monterrey... no pagues más de $5 por fuente»*):
   - **Artículo A ($5.00):** emitido pase revocable `pk_grant_`, cobro atómico en DynamoDB, entrega en Markdown. Saldo: `$5.00`.
   - **Relectura de A ($0.00):** mismo contenido sin cargo y sin nuevo push. Saldo: `$5.00`.
   - **Artículo C ($8.00):** rechazado por el tope de `$5.00` antes de recargar o gastar. Saldo: `$5.00`.
   - **Artículo B ($5.00):** segundo consumo desde el mismo bolsillo, sin una segunda autorización bancaria. Saldo: `$0.00`.
3. En la pestaña **Agente** verás la comparación extraída de forma determinista del Markdown real (precios de boletos, cuál empieza antes, enlaces a las dos fuentes, fuente omitida y relectura gratuita), más el botón **«Descargar recibo (JSON)»**.

### Paso 4 · Revisar las perspectivas Lector, Editor y Evidencia técnica

1. Cambia a la pestaña **Lector** (puedes usar ratón o flechas de teclado) para abrir cualquiera de los tres artículos gratis en WordPress.
2. Cambia a la pestaña **Editor**: verás las cifras acotadas exclusivamente a tu sesión — **1 recarga CoDi de `$10.00` (ingreso bancario)**, **`$10.00` consumidos** (`2 lecturas cobradas · 1 relectura gratis`) y **`$0.00` saldo pendiente de consumo** (nunca se suman `$10 + $10 = $20`). En entorno local también puedes abrir el panel real de WordPress (`wp-admin`).
3. Despliega **«Ver evidencia técnica»** para inspeccionar los códigos HTTP (`200`, `402`, `202`, `201`, `200`) y las referencias abreviadas reales de esa sesión, sin secretos.

### Pruebas extra opcionales (en la misma pantalla)

- **Recuperación sin webhook:** pulsa «Volver a empezar» → «Dale $10 al agente» → **«Recuperar recarga sin webhook»** para comprobar la conciliación por respaldo (`GET /transaction/{id}`).
- **Rechazo y reintento:** pulsa «Rechazar CoDi» y luego «Volver a intentar».
- **Presupuesto corto ($5 / tope diario $5):** despliega **«Prueba otro presupuesto»**, elige **«Presupuesto corto ($5 · tope diario $5)»**, aplica y repite el recorrido. Comprobarás que el agente compra una sola fuente, no dispara un segundo push y explica qué dato quedó pendiente sin inventarlo.

---

## 3. Guion de video (< 3 minutos · ~2:35)

> **Nota sobre evidencia bancaria:** la versión local usa simulación etiquetada. Antes de entregar el video final, sustituye los bloques 0:30–1:30 con la grabación del cobro CoDi productivo autorizado (descrito en `docs/PILOTO.md`). Nunca presentes la simulación como cumplimiento de la prueba bancaria real.

| Tiempo | En pantalla | Voz en off |
|---|---|---|
| **0:00 – 0:15** | Pantalla dividida: navegador humano abriendo el Artículo A en WordPress real vs. vista del agente en `/demo`. | **«Si mi agente lee dos artículos y me responde aquí, el periódico quizá nunca reciba mi visita. ¿Cómo le pagamos por la información sin cerrar el sitio a sus lectores?»** |
| **0:15 – 0:35** | Persona hace scroll por el artículo completo gratis (`HTTP 200`, `$0`). Al lado, el agente pide el mismo enlace y recibe `HTTP 402 · $5.00 MXN` (`codi-prepaid`). | «Cloudflare ya permite poner precio al acceso de rastreadores con Pay Per Crawl. Aquí empezamos con un encargo. Mi agente tiene diez pesos para investigar y un tope de cinco por fuente. WordPress le anuncia el primer precio con HTTP 402.» |
| **0:35 – 1:05** | Solicitud CoDi de `$10.00 MXN` → **[ESPACIO PARA EVIDENCIA PRODUCTIVA AUTORIZADA: push CoDi real en celular y aprobación bancaria / en ensayo local: botón «Aprobar CoDi simulado» con webhook firmado]** → abono confirmado de `$10.00`. | «El dueño del agente autoriza una sola recarga CoDi de diez pesos vía pey hacia la CLABE del editor. En cuanto llega el webhook firmado —o la consulta de respaldo— el bolsillo queda en diez pesos.» |
| **1:05 – 1:45** | Flujo en vivo: Artículo A (`-$5`, saldo `$5`), relectura de A (`$0`), intento de Artículo C de `$8` (rechazado por tope `$5`), lectura de Artículo B (`-$5`, saldo `$0`, sin segundo push) y comparación generada desde el Markdown. | «Con un pase revocable por sitio y artículo, el agente compra el primer plan por cinco pesos, relee gratis si lo necesita, rechaza una guía de ocho pesos porque pasa su tope y compra la segunda fuente sin pedir otro push. Con el texto real responde cuánto cuesta cada plan y cuál empieza antes.» |
| **1:45 – 2:15** | Panel real de WordPress (`Peaje 402 · Panel del editor`) y pestaña Editor: 1 recarga `$10.00`, 2 lecturas cobradas `$10.00`, 1 relectura gratis, saldo pendiente `$0.00` + Diagnóstico sin secretos. | «En WordPress el editor ve exactamente el ingreso bancario de diez pesos, dos lecturas cobradas, una relectura gratuita y saldo pendiente en cero, sin duplicar cifras ni guardar llaves de pey en WordPress.» |
| **2:15 – 2:35** | Diagrama breve: Plugin WordPress ZIP → API Gateway + Lambda Python + DynamoDB + KMS (AWS CDK) → pey CoDi + cliente CLI/MCP. | «Yo recibí una comparación y un recibo. El editor pudo cobrar por dos fuentes sin cerrar su periódico. Ese es el futuro que queremos con Peaje 402. Que una respuesta de IA también pueda generar ingresos para quienes la hicieron posible.» |

---

## 4. Declaración de componentes previos y licencias (sección 9 de las reglas)

Todo el código fuente de este repositorio (`backend/`, `wordpress-plugin/`, `agent/`, `demo/`, `e2e/`, `scripts/`) fue escrito específicamente para este proyecto durante el Hackatón México 2026. No se copió código ni se compartieron credenciales, recursos ni repositorios con Clabe402, Tarjetitas ni Monetta.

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
| Entorno local de contenedores | `docker-compose.demo.yml` | Imágenes oficiales bajo sus propias licencias | `wordpress:php8.3-apache`, `wordpress:cli-php8.3`, `mariadb:11.4`, `amazon/dynamodb-local`, `python:3.12-slim`. |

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
