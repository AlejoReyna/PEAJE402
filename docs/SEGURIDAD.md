# Seguridad · Peaje 402

## 1. Qué protegemos

| Activo | Por qué importa |
|---|---|
| Dinero del dueño del agente | Un push de más o un abono de menos es dinero real perdido. |
| Ingreso del editor | Un artículo entregado sin cobro o un cobro duplicado rompen la confianza. |
| Llave de pey de cada editor | Permite crear cobros CoDi a su nombre. |
| Llave maestra del agente (`pk_agent_`) | Permite pedir recargas y pases. |
| Contenido de pago | Si se filtra por otra ruta, nadie paga. |

## 2. Modelo de amenazas y defensas

| Amenaza | Defensa | Prueba |
|---|---|---|
| Carrera: muchos pedidos simultáneos mandan varios pushes | Reserva condicional en DynamoDB; solo el ganador llama a pey | `test_concurrent_requests_send_exactly_one_push[24]` |
| Push ambiguo reintentado | Estado AMBIGUOUS sin segundo push automático | `test_ambiguous_push_is_reused_never_second_push` |
| Webhook falsificado | Firma Standard Webhooks sobre los bytes originales y verificación cruzada con `GET /transaction/{id}`; firma inválida no cambia nada | `test_invariants.py`, `test_security.py` |
| Webhook repetido o desordenado | Abono idempotente por `transactionId` | `test_money_p0.py` |
| Importe alterado | Centavos enteros exactos, moneda MXN, método CODI; si no coincide, AMOUNT_MISMATCH a revisión | `test_official_webhook_shape_credits_exact_amount` |
| Saldo negativo o cobro doble | Transacción atómica con condiciones; un cargo por artículo | `test_invariants.py` |
| Blog malicioso roba la llave del agente | La llave maestra solo va al backend; el blog recibe un pase acotado a sitio, artículo y tope, válido 300 s y revocable; el backend rechaza la llave maestra en `/charge` en producción | `test_security.py`, `agent/tests` |
| Redirección a un sitio ajeno o a la red interna | El agente exige HTTPS, valida origen y `site_id` permitidos, quita credenciales en redirecciones y bloquea destinos privados fuera del modo local | `agent/tests/test_agent.py` |
| Fuga del contenido de pago | El plugin protege artículo, REST, RSS, búsqueda, archivos, extractos, embeds y entradas con contraseña; respuestas pagadas con `Cache-Control: no-store` y `Vary` | `e2e/test_real_wordpress_demo.py` (WordPress real) |
| CSRF en el panel | Nonces de WordPress y `edit_post` por entrada; salida escapada | revisión de código (sin prueba automática todavía) |
| Registro de sitios abierto | `POST /sites` exige un token guardado en SSM SecureString | `test_hardening.py` |
| Rutas de simulación en producción | No existen en la Lambda ni en la plantilla del piloto; en la demo pública el proxy las responde con 404 | `test_cdk.py` |
| Origen de la demo expuesto | Grupo de seguridad que solo admite la lista de prefijos de CloudFront en el puerto 80; sin SSH; IMDSv2 | `test_cdk.py` |
| Credenciales de demo débiles | Se generan al azar en cada máquina (`.demo-state/demo.env`, permisos 0600); sin `chmod 777` | `scripts/demo-secrets.sh` |
| Abuso de la demo pública | Límites por visitante en nginx (páginas, acciones, API) y en el backend (pushes por celular por hora) | `deploy/cloud-demo/nginx.conf` |
| Inyección de instrucciones en el contenido | El Markdown descargado es dato; nunca cambia topes, destinos ni gastos | diseño del agente |

## 3. Límites honestos

- La detección de agentes por `User-Agent` y `Accept` es heurística y cooperativa. Un bot que se hace pasar por navegador recibe el HTML como cualquier persona. Peaje 402 cobra a agentes que aceptan pagar, no bloquea bots hostiles.
- La identidad que declara un agente (por ejemplo su `User-Agent`) no está verificada; el panel distingue identidad declarada de pase verificado.
- No hay evidencia de que ChatGPT, Claude, Perplexity u otros bots comerciales paguen con este esquema; no hay acuerdos con ellos.
- El caché de página completa mal configurado delante de WordPress podría mezclar respuestas; ver la regla de caché en `docs/PILOTO.md`.
- pey no ofrece hoy un endpoint para cancelar un push ni para devolver dinero; las devoluciones de saldo no usado dependen del editor.
- Nada de esto se ha probado con dinero real todavía.

## 4. Reportar un problema

Escribe al autor por el repositorio privado. No publiques llaves ni datos de pago en issues.
