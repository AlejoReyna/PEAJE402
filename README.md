# Peaje 402

Un plugin de WordPress que cobra en pesos, con CoDi, a los agentes de IA que leen un blog. Las personas siguen leyendo gratis.

Un bot como ChatGPT-User, Claude-User o PerplexityBot que pide un artículo recibe un `402 Payment Required` con el precio. Su dueño carga un bolsillo para ese sitio con un push de CoDi a su celular. Desde ahí el bot paga cada artículo solo, dentro de los topes que su dueño puso. El dinero llega a la CLABE del dueño del blog, con su propia llave de pey.

## Cómo está armado

```
 agente (CLI / MCP)            blog WordPress + plugin             backend (AWS, us-east-2)
 ───────────────────          ─────────────────────────          ─────────────────────────────
 GET /articulo  ───────────▶  detecta agente, pide cobro  ─────▶  API Gateway HTTP + Lambda (Python 3.12)
                ◀── 402 ────  PAYMENT-REQUIRED (x402)              DynamoDB (tabla única) + KMS
 POST /agents/request ─────────────────────────────────────────▶  push de CoDi con la llave del sitio (pey)
 (el dueño aprueba en su app del banco)                    pey ─▶  webhook firmado → abona el bolsillo
 GET /articulo + llave ────▶  /charge (cargo atómico)   ─────▶
                ◀── 200 ────  markdown + crawler-charged
```

- **`wordpress-plugin/peaje-402/`**: el plugin en PHP. Trae un asistente de 3 pasos (pegar la llave de pey y listo), un panel con ingresos y movimientos, un precio por artículo, un bloque "Corte" para el muro de pago, y un muro para lectores humanos que pagan con su celular si el dueño lo activa. Detecta agentes por user agent, por `Accept: text/markdown` o JSON, por los encabezados `crawler-*` de Cloudflare o por una llave de Peaje. Deja pasar gratis a los buscadores (Googlebot, Bingbot y otros).
- **`backend/`**: Lambda en Python 3.12 con DynamoDB y KMS, desplegado con AWS CDK. Guarda la llave de pey de cada sitio cifrada con KMS, manda los push de CoDi, recibe los webhooks de pey (Standard Webhooks), lleva los bolsillos por agente y por sitio, y hace cada cargo de forma atómica con `TransactWriteItems`.
- **`agent/`**: el cliente del agente: biblioteca de Python, CLI `peaje402` y servidor MCP para Claude Code, Claude Desktop o Cursor.
- **`e2e/`**: prueba de punta a punta con el backend local, el blog de prueba en `php -S` y el CLI.

### El 402

Sigue x402 v2 con un esquema propio, `codi-prepaid` en la red `codi:mx`:

- `PAYMENT-REQUIRED`: JSON en base64 con `scheme`, `network`, `asset: MXN`, `amount`, `payTo` (el id del sitio) y, en `extra`, la URL para cargar el bolsillo, el monto sugerido y la URL para humanos.
- `crawler-price`: el precio, como en el modelo pay-per-crawl de Cloudflare. El agente puede mandar `crawler-max-price`, y en el 200 vuelve `crawler-charged`.

### Dinero y seguridad

- Cada dueño de blog usa su propia llave de pey y cobra en su propia CLABE. No hay una cartera común.
- El dueño del bot pone un tope por artículo, un tamaño de bolsillo por sitio y un tope diario. El backend rechaza cualquier cargo que pase de ahí.
- El plugin firma cada llamada al backend con HMAC-SHA256 (sitio, hora, método, ruta y cuerpo), con 5 minutos de tolerancia.
- Los webhooks de pey se verifican con su secreto `whsec_`. Si no hay webhook, el backend consulta `GET /transaction/{id}` en pey para confirmar el pago.
- Un abono no se aplica dos veces y un cargo no deja el bolsillo en negativo.
- Máximo 3 push por celular por hora, y 5 solicitudes por IP por hora en el muro para humanos.
- `DEMO_CENT_MODE=1` cobra 1 centavo real por push y abona el monto nominal, para la demo.

## Probarlo en tu computadora

No hace falta AWS ni pey: el backend local usa moto (DynamoDB simulado) y un pey simulado.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r backend/requirements-dev.txt -r backend/requirements.txt
pip install -e "agent[mcp,dev]"

pytest backend/tests agent/tests e2e          # 55 pruebas

cd wordpress-plugin/peaje-402 && composer install && vendor/bin/phpunit   # 20 pruebas
cd ../../backend && npx aws-cdk@2 synth -c demo_wordpress=true            # plantilla limpia
```

Para verlo a mano, con tres terminales:

```bash
# 1. backend local con pey simulado
python backend/local_server.py --port 8402

# 2. registra un sitio y levanta el blog de prueba
curl -s -X POST localhost:8402/sites -d '{"name":"Blog de prueba","url":"http://127.0.0.1:8080","pey_api_key":"sk_demo"}'
PEAJE402_API_URL=http://127.0.0.1:8402 PEAJE402_SITE_ID=site_... PEAJE402_SITE_SECRET=ss_... \
  php -S 127.0.0.1:8080 wordpress-plugin/dev/harness.php

# 3. el agente
peaje402 init --celular 8112345678 --api http://127.0.0.1:8402
peaje402 get http://127.0.0.1:8080/2026/12/precios-de-la-tortilla/
#   en otra terminal, aprueba el push simulado:
curl -s localhost:8402/dev/pey/pushes
curl -s -X POST localhost:8402/dev/pey/approve/<transactionId>
peaje402 saldo
```

Para usarlo desde Claude Code: `claude mcp add peaje -- peaje402 mcp`. El servidor expone `peaje_fetch` y `peaje_saldo`.

Para instalar el plugin en un WordPress: `bash scripts/zip-plugin.sh` arma `dist/peaje-402.zip`.

La guía para desplegar en AWS y cobrar de verdad está en [docs/DEPLOY.md](docs/DEPLOY.md).

## Declaración de componentes previos (sección 9 de las reglas)

Todo el código de este repositorio se escribió durante el hackathon. Esto es lo que ya existía y se usó:

- **Patrón de integración con pey**: la forma del webhook (`codi.pn.payment_received`, `transactionId`, `metadata.externalMetadata`) y el uso de `POST /codi/pn` y `GET /transaction/{id}` se tomaron como referencia de Clabe402, otro proyecto del mismo autor. No se copió código: Clabe402 está en TypeScript y Peaje 402 en Python y PHP.
- **Especificaciones públicas**: x402 v2 (encabezado `PAYMENT-REQUIRED`), los encabezados `crawler-price`, `crawler-max-price` y `crawler-charged` del modelo pay-per-crawl de Cloudflare, Standard Webhooks, y la API pública de pey.
- **Bibliotecas de código abierto**: AWS CDK (`aws-cdk-lib`, `constructs`), `boto3`, `moto`, `pytest`, el SDK de MCP para Python (`mcp`) y PHPUnit. El plugin usa solo funciones de WordPress, sin dependencias.
- **Infraestructura**: AWS (API Gateway, Lambda, DynamoDB, KMS y, para la demo, Lightsail con la imagen de WordPress de Bitnami).
- **Herramientas**: el código se escribió con ayuda de Claude.

## Límites conocidos

- Un caché de página completa (WP Super Cache, el caché de Cloudflare o el del hosting) puede servirle al bot la página cacheada sin pasar por el plugin. Hay que excluir de caché a los agentes, o dejar que el caché respete `Vary: User-Agent, Accept`.
- El webhook se registra a mano en el portal de pey. No encontré en la documentación pública una API para registrarlo, así que el asistente muestra la URL para pegarla.
- En el 402, `amount` va en pesos con decimales (`"5.00"`) y no en unidades atómicas como en los esquemas de x402 sobre cadenas. Es un esquema propio, así que lo dejé legible.
- Los bolsillos son por sitio a propósito: cada blog cobra con su propia llave y no hay dinero que cruce de un dueño a otro.
- No hay una tarea periódica que limpie las solicitudes de push que quedaron pendientes. Expiran solas por TTL en DynamoDB y el agente las marca como vencidas cuando las consulta.
- El paquete `peaje402` no está publicado en PyPI. Se instala desde este repositorio.

## Licencia

GPL-2.0-or-later, como WordPress.
