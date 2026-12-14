# Peaje 402 · Guía para agentes

**El futuro de internet necesita una forma de pagarle a quien lo escribe.** Si un agente consulta varias fuentes y responde en el chat, el editor puede perder la visita que financiaba su trabajo. Peaje 402 permite que el editor cobre por la consulta estructurada de agentes compatibles y mantenga abierto el artículo para las personas.

## Decisiones de producto

- **Lectura humana gratuita siempre.** Una persona que abre un artículo público en el navegador obtiene el HTML completo sin registro, pago ni solicitud bancaria. Conserva este recorrido al cambiar detección, caché, plantillas o textos.
- **El usuario delega un presupuesto.** El editor fija el precio en WordPress. El dueño del agente autoriza la recarga CoDi vía pey. El agente decide qué fuentes caben en el presupuesto y entrega resultados y recibo. En el diseño, muestra quién decide, qué información obtiene y qué cobra el editor.
- **Alcance preciso.** La integración requiere agentes cooperativos. El esquema propio `codi-prepaid` está inspirado en x402. Evita prometer compatibilidad universal, protección contra todo scraping o cobros automáticos a bots desconocidos.
- **Visión y evidencia.** [Pay Per Crawl de Cloudflare](https://blog.cloudflare.com/introducing-pay-per-crawl/) es un precedente independiente. Aquí el foco es la investigación por encargo en pesos mexicanos. Presenta el ejemplo de investigar rentas con $50 como visión de futuro. La demo actual compara planes de Monterrey con $10.
- **Hipótesis comercial.** Con el HTML abierto, la pregunta clave es por qué pagaría un agente. Explora acuerdos con editores que aporten datos estructurados, confiables y actualizados sobre vivienda, negocios, mercados, fiscalidad o periodismo especializado. Las herramientas para editores, la administración de agentes y las integraciones empresariales son oportunidades por validar.

## Dónde trabajar

Desde la raíz, revisa `git status --short` y conserva los cambios ajenos. Consulta [README.md](README.md) para preparar el entorno. Usa el código y el Makefile actuales para verificar comandos y comportamiento.

| Cambio | Punto de entrada | Qué comprobar |
|---|---|---|
| Acceso y precio | `wordpress-plugin/peaje-402/includes/` · `class-detector.php`, `class-gate.php`, `class-x402.php` | Misma URL, HTML humano gratuito, 402 con precio y 200 autorizado en Markdown o JSON. La caché debe separar las respuestas. |
| Abonos y consumos | `backend/src/peaje/` · `service.py`, `store.py`, `webhooks.py`, `pey.py` | Firma, conciliación, idempotencia, aislamiento por sitio y saldo tras reintentos. |
| Cliente y MCP | `agent/peaje402/` · `engine.py`, `config.py`, `mcp_server.py` | Topes antes de gastar, destino permitido y explicación de fuentes omitidas. |
| Demo | `demo/session_service.py`, `demo/extractor.py`, `demo/templates/`, `demo/static/` | Lector, agente, editor y recibo deben reflejar los mismos eventos. La comparación se deriva del contenido real de WordPress. |
| Presentación | `demo/static/copy.js`, [guion del concurso](docs/CONCURSO.md), README | Español mexicano claro. Conserva visible el aviso de simulación durante la demo local. |

## Dinero y permisos

- Calcula en centavos enteros de MXN. Mantén un bolsillo por sitio y abono directo a la cuenta de cada editor. Una recarga y su consumo representan el mismo dinero.
- Conserva los cuatro límites de precio por artículo, recarga, saldo por sitio y gasto diario. En el cliente se llaman `max_article`, `pocket`, `max_balance` y `daily_cap`. Comprueba su correspondencia con el backend cuando cambies el contrato.
- Ante una respuesta bancaria incierta, concilia antes de repetir la solicitud. Verifica firma sobre el cuerpo original del webhook y coteja identidad de la operación, sitio, método, moneda e importe antes de acreditar. Prueba duplicados, concurrencia y eventos tardíos.
- La llave maestra `pk_agent_` nunca viaja al blog. Usa pases `pk_grant_` efímeros y revocables limitados a sitio, artículo y tope. Evita registrar credenciales y datos bancarios en capturas, recibos o logs.
- Mantén separados el ensayo local, el [despliegue](docs/DEPLOY.md) y el [piloto bancario](docs/PILOTO.md). El ensayo local usa pagos simulados. Un preflight aprobado no demuestra un cobro real.

## Cómo verificar

Elige las pruebas según el cambio. Ejecuta los comandos desde la raíz.

| Alcance | Comando |
|---|---|
| Backend y agente | `.venv/bin/pytest backend/tests agent/tests -q` |
| Plugin PHP y ZIP instalable | `make test-php` con Docker y `make package` para regenerar el ZIP desde el plugin |
| Infraestructura | `make test-cdk` para demo y `make preflight` para paquete, síntesis productiva y pruebas seleccionadas sin desplegar |
| Integración | `make demo` y luego `make test-python` para incluir E2E. Revisa los casos omitidos. |
| Recorrido completo | `make verify` incluye WordPress local y verificación de navegador. Ejecuta las pruebas visuales separadas de los E2E que desactivan el plugin. |

**Caso de aceptación en [la demo local](http://127.0.0.1:8400/demo).** Abre gratis el artículo A. Autoriza una recarga simulada de $10 con tope de $5 por artículo. Compra A por $5, relee A gratis, rechaza C de $8 antes de recargar y compra B por $5. Comprueba en el recibo y WordPress una recarga, dos lecturas cobradas, una relectura gratuita, $10 de ingreso y saldo cero. Con presupuesto de $5, explica qué dato falta sin inventarlo.

Si cambias la interfaz, revisa móvil, escritorio, teclado y movimiento reducido. Al entregar, indica qué verificaste y qué quedó sin comprobar. Distingue resultados locales de pruebas productivas.

## Pitch principal (bounty WordPress / pey)

> Google construyó una economía alrededor del clic. La inteligencia artificial está construyendo un internet donde ese clic puede desaparecer.
>
> Cloudflare ya comenzó a explorar cómo cobrarle a la inteligencia artificial por acceder al contenido.
>
> Nosotros queremos llevar esa posibilidad a cualquier WordPress mexicano.
>
> Con Peaje 402, un creador establece cuánto cuesta consultar su conocimiento, una persona decide cuánto puede gastar su agente y CoDi permite que el dinero llegue directamente al creador.
>
> Queremos que cada respuesta de inteligencia artificial pueda generar ingresos para quienes hicieron posible esa respuesta.
