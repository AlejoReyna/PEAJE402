# Arquitectura · Peaje 402

Peaje 402 tiene cuatro piezas: el plugin de WordPress, el backend serverless en AWS, el cliente del agente (biblioteca, CLI y servidor MCP) y la demo para el jurado.

## 1. Diagrama

```
                    ┌──────────────────────────── AWS us-east-2 (CDK · Peaje402Piloto) ───────────────────────────┐
                    │                                                                                               │
 Agente compatible  │   API Gateway HTTP ──▶ Lambda Python 3.12 (ARM64) ──▶ DynamoDB (una tabla, PITR, RETAIN)      │
 (peaje402 / MCP)   │        │ throttling 20/40      │        │                                                    │
   │                │        │                       │        └──▶ KMS (rotación) cifra llave pey, HMAC y whsec     │
   │ 1 GET artículo │        │                       └──▶ SSM SecureString (token de registro de sitios)            │
   ▼                │        │                                                                                      │
 WordPress + plugin │        │◀──── 5 webhook Standard Webhooks codi.pn.payment_received ───── pey ──▶ banco (CoDi) │
   │ 2 HTTP 402     │        │────── 4 POST /codi/pn  ·  GET /transaction/{id} (respaldo) ────▶ pey                 │
   │                └────────┼──────────────────────────────────────────────────────────────────────────────────────┘
   │ 3 POST /agents/request ─┘ (reserva atómica: una sola recarga activa por agente y sitio)
   │ 6 POST /agents/grants  → pase pk_grant_ (sitio + artículo + tope, 300 s)
   │ 7 GET artículo + pase  → el plugin prepara el Markdown → POST /charge (transacción atómica) → 200 + Markdown
```

Las personas nunca pasan por el backend: el plugin les sirve el HTML normal, gratis y sin registro.

## 2. Flujo del dinero (ejemplo de la demo)

| Paso | Banco del editor | Saldo del agente en ese sitio | Panel del editor |
|---|---|---|---|
| El agente pide el artículo A ($5) | — | $0 | — |
| WordPress responde 402; el backend reserva y manda 1 push CoDi de $10 | — | $0 (recarga pendiente) | Pendiente $10 |
| El dueño del agente aprueba en su banco; pey confirma; se abona $10 una vez | **+$10** | $10 | CoDi recibido $10 |
| Se cobra A | — | $5 | Consumido $5 |
| Relee A | — | $5 (gratis) | Relecturas 1 |
| Intenta C ($8): pasa su tope de $5, se rechaza sin cobrar | — | $5 | — |
| Compra B | — | $0 | Consumido $10 |

El único dinero que llega al banco del editor es la recarga CoDi aprobada ($10). Los cobros por artículo descuentan saldo prepagado, no son ingresos nuevos. Por eso el panel nunca muestra $20.

## 3. Máquina de estados de una recarga

```
           reserva condicional
 (nada) ───────────────────────▶ INITIATING ──pey OK──▶ PENDING ──pago verificado──▶ PAID
                                    │                    │  │                          ▲
                     timeout/5xx/   │                    │  └─saldo máximo lleno──▶ PAID_HELD (obligación pendiente)
                     Lambda murió   ▼                    │                              │ se libera al haber espacio
                                AMBIGUOUS                ├─agente deja de esperar─▶ ABANDONED ─pago tardío─▶ PAID
                     (nunca segundo push automático)     ├─vence el plazo─────────▶ EXPIRED ───pago tardío─▶ PAID
                                    │                    └─proveedor rechaza──────▶ REJECTED
                    vence + margen  ▼                pey 4xx definitivo ─▶ FAILED
                          AMBIGUOUS_EXPIRED ─▶ cola de revisión    importe distinto ─▶ AMOUNT_MISMATCH ─▶ revisión
```

Reglas que hacen cumplir estos estados:

- **Una sola recarga activa por agente y sitio.** La intención se guarda en DynamoDB con una escritura condicional antes de llamar a pey. Solo quien gana la condición manda el push. En pruebas, 24 pedidos simultáneos producen exactamente 1 push (antes de esta versión producían 24).
- **Resultado ambiguo, sin segundo push.** Si no se sabe si pey recibió el push, la recarga queda AMBIGUOUS y bloquea pushes nuevos hasta que venza el plazo y pase a revisión.
- **Pago tardío.** Un pago verificado después de cancelar, abandonar o vencer se abona igual, una sola vez por `transactionId`.
- **Webhooks duplicados o desordenados.** El abono es idempotente; cada webhook se contrasta con `GET /transaction/{id}`.
- **Tope de saldo.** Un pago que no cabe en el saldo máximo queda como PAID_HELD (obligación registrada), nunca se pierde ni se abona de más.
- **Tiempos.** Pase 300 s; push CoDi 360 s (mínimo de pey); el agente espera hasta 420 s. Tras aprobar, el agente pide un pase nuevo y nunca vuelve a recargar porque se le venció un pase.

## 4. Cobro por artículo

1. El agente envía el pase `pk_grant_` (en `Authorization` y en `X-Peaje-Authorization`, por si un proxy elimina el primero).
2. El plugin prepara primero el Markdown del artículo; si no puede, no cobra.
3. `POST /charge` descuenta saldo con una transacción de DynamoDB: un cargo por artículo por agente y sitio, saldo nunca negativo, tope diario y tope por artículo (incluido $0).
4. Solo con la autorización del backend el plugin entrega el contenido. Reintentar no cobra dos veces; releer es gratis.

## 5. Entornos

| Entorno | Qué es | pey | Datos | Rutas de simulación |
|---|---|---|---|---|
| Local (`make demo`) | Docker: MariaDB, DynamoDB Local, backend, WordPress real y `/demo` | simulado | sintéticos | sí, con token sintético y solo en 127.0.0.1 |
| Demo pública (`Peaje402DemoPublica`) | CloudFront HTTPS → EC2 Graviton con los mismos contenedores y un proxy nginx | simulado | sintéticos, generados en la instancia | bloqueadas en el proxy (404) |
| Piloto (`Peaje402Piloto`) | API Gateway + Lambda + DynamoDB + KMS + SSM | real (llave de cada editor) | reales | no existen |

La demo pública usa el pey simulado y DynamoDB Local dentro de la instancia porque el simulador vive en memoria y no funciona repartido entre varias Lambdas. El piloto es el backend serverless real que pide el bounty.

## 6. Esquema HTTP 402 (`codi-prepaid`)

Es un esquema propio de Peaje 402 sobre HTTP 402, inspirado en x402 (`PAYMENT-REQUIRED`) y en los encabezados `crawler-price`, `crawler-max-price` y `crawler-charged`. No usa blockchain ni stablecoins, y no es compatible con clientes x402 genéricos. El sitio lo anuncia en `/.well-known/peaje402.json` y `/wp-json/peaje402/v1/discovery`; ese documento dice explícitamente que no es un estándar global.
