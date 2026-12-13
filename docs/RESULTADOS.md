# Resultados verificados · Peaje 402

Fecha: 13 de diciembre de 2026. Rama `claude-opus-peaje402-bounty-final`. Todo con simuladores y credenciales sintéticas; nada desplegado ni cobrado.

## 1. Pruebas

| Suite | Resultado | Evidencia |
|---|---|---|
| Python: backend, agente y punta a punta con WordPress real en Docker | **149 pasan, 0 fallan, 0 omitidas** | `evidencia/pruebas-python.txt` |
| PHPUnit del plugin | **33 pruebas, 111 aserciones, OK** | `evidencia/pruebas-php.txt` |
| Preflight (ZIP + SHA-256, síntesis de ambas pilas, auditoría de plantilla, 61 pruebas) | **Aprobado** | `evidencia/preflight.txt` |
| `cdk synth` de `Peaje402Piloto` y `Peaje402DemoPublica` con `-c sintetico=true` | **Ambas sintetizan, sin consultar AWS** | `evidencia/cdk-synth-recursos.txt` |
| Revisión visual en navegador (5 tamaños × 2 vueltas) | **No ejecutada aquí**: este entorno no tiene navegador. Script listo: `make visual` | `scripts/verify-browser.py` |

Desglose de las 149: backend 102 (incluye 15 de regresión de dinero, 10 de invariantes, 10 de plantillas CDK), agente 28, punta a punta 19 (WordPress real, MCP por stdio).

## 2. Antes y después

| Caso | Versión B (cbc71f4) | Esta versión |
|---|---|---|
| 24 pedidos de recarga simultáneos | 24 pushes CoDi | 1 push |
| Regresiones de dinero (15) | 10 fallan, 5 pasan (`evidencia/antes-regresiones-p0.txt`) | 15 pasan |
| Push ambiguo (timeout de pey) | se reintentaba | AMBIGUOUS, sin segundo push, a revisión |
| Pago aprobado después de cancelar o vencer | se perdía | se abona una vez |
| Pago que no cabe en el saldo máximo | se perdía | obligación pendiente (PAID_HELD) |
| Pase vencido durante la aprobación | nueva recarga | pase nuevo, sin recargar |
| Cobro antes de tener el contenido listo | posible | el plugin prepara el Markdown y luego cobra |
| Llave maestra del agente en `/charge` | aceptada | rechazada en producción |
| Destinos privados desde el agente | permitidos | bloqueados fuera del modo local |
| Credenciales de la demo | fijas y `chmod 777` | generadas al azar, 0600 |
| Valores por defecto | inconsistentes | recarga $10, precio $5, tope por artículo $5, tope diario $10, saldo máximo $10 |
| Panel del editor | mezclaba recargas y cobros | CoDi recibido, consumido, disponible, pendiente, lecturas, relecturas, top de artículos, comparación por periodo |
| Despliegue | backend CDK + Lightsail con SSH abierto | piloto serverless + demo pública con CloudFront, sin SSH |

## 3. Lo que no está verificado

- Ningún cobro CoDi real. El primer cobro de $10 está descrito en `docs/PILOTO.md`.
- Ningún despliegue en AWS (solo síntesis).
- El recorrido del agente a través de CloudFront en la demo pública.
- Revisión visual en navegador real y capturas de pantalla.
