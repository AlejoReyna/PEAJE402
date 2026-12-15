# Entrega · Peaje 402 (Bounty WordPress de pey)

Rama `claude-opus-peaje402-bounty-final`, base `gemini-neon-peaje402` (cbc71f4). Modelo: Claude Opus 5.5. Nada empujado a GitHub, desplegado ni cobrado.

El archivo de reglas del bounty (`BOUNTY_WORDPRESS_PEAJE402.md`) no estuvo disponible en este entorno. Los requisitos se tomaron de las reglas públicas del bounty: proyecto desplegado con CDK, Lambda y API Gateway en Python, DynamoDB, cierre el 15 de diciembre.

## 1. Qué se entrega

| Pieza | Dónde |
|---|---|
| Plugin ZIP y su SHA-256 | `dist/peaje-402.zip`, `dist/peaje-402.zip.sha256` (`bash scripts/zip-plugin.sh`) |
| Demo local | `make demo` → `http://127.0.0.1:8400/demo` (en tu computadora) |
| CDK | `backend/app.py`: `Peaje402Piloto` y `Peaje402DemoPublica` |
| Demo pública (contenedores) | `deploy/cloud-demo/` |
| Documentos | `README.md` y `docs/` (CONCURSO, ARQUITECTURA, SEGURIDAD, DEPLOY, PILOTO, RESULTADOS, VIDEO, ENTREGA) |
| Evidencia | `evidencia/` (resultados de pruebas, preflight, síntesis) |
| Revisión visual | `make visual` (script listo; no se pudo correr aquí) |

## 2. Estado por requisito

Etiquetas: COMPLETADO Y VERIFICADO · IMPLEMENTADO, PENDIENTE DE VALIDACIÓN PRODUCTIVA · BLOQUEADO POR ACCESO O AUTORIZACIÓN DE ALEXIS · PENDIENTE.

| Requisito | Estado |
|---|---|
| Reserva atómica: una recarga activa por agente y sitio (24 simultáneos → 1 push) | COMPLETADO Y VERIFICADO |
| Máquina de estados, pago tardío, webhooks duplicados o desordenados, cola de revisión, pago retenido por tope | COMPLETADO Y VERIFICADO (con pey simulado) |
| Tiempos: pase 300 s, push 360 s, espera 420 s; pase nuevo tras aprobar | COMPLETADO Y VERIFICADO |
| Valores por defecto $10 / $5 / $5 / $10 / $10 | COMPLETADO Y VERIFICADO |
| Cobro solo con contenido listo; reintentos sin doble cobro; relecturas gratis; topes de $0 | COMPLETADO Y VERIFICADO |
| Alineación con el OpenAPI de pey en centavos enteros | IMPLEMENTADO, PENDIENTE DE VALIDACIÓN PRODUCTIVA |
| Panel del editor sin $20 como ingreso | COMPLETADO Y VERIFICADO (WordPress real en Docker) |
| Seguridad del agente (pases, HTTPS, destinos privados, permisos 0600) | COMPLETADO Y VERIFICADO |
| Protección del contenido en WordPress (REST, RSS, búsqueda, archivos, extractos, embeds, contraseña) | COMPLETADO Y VERIFICADO |
| Puesta en marcha, indicadores, panel, precio por artículo, bloque, acciones masivas | COMPLETADO Y VERIFICADO (pruebas e2e); revisión visual PENDIENTE |
| Demo con caseta movida por eventos reales, prueba de contenido, experimentos, calculadora, descubrimiento | COMPLETADO Y VERIFICADO (API y HTML); revisión visual PENDIENTE |
| Cliente: consulta de precio sin pagar, MCP | COMPLETADO Y VERIFICADO |
| CDK piloto y demo pública (synth) | COMPLETADO Y VERIFICADO |
| Despliegue en AWS | BLOQUEADO POR ACCESO O AUTORIZACIÓN DE ALEXIS |
| Primer cobro CoDi real | BLOQUEADO POR ACCESO O AUTORIZACIÓN DE ALEXIS |
| Revisión visual en 5 tamaños × 2 vueltas y capturas | PENDIENTE (este entorno no tiene navegador; Alexis corre `make visual`) |
| Video | PENDIENTE (guion en `docs/VIDEO.md`) |

## 3. Pasos que solo Alexis puede hacer

1. Traer la rama a su Mac (ver el LEEME junto al bundle) y correr `make demo` y `make visual`.
2. Revisar y decidir si empuja la rama y la fusiona.
3. Desplegar `Peaje402DemoPublica` en su cuenta (unos minutos; `docs/DEPLOY.md` §5) y compartir `DemoUrl` con el jurado.
4. Para el piloto: crear el token en SSM, desplegar `Peaje402Piloto`, instalar el ZIP en un WordPress con HTTPS, pegar su llave de pey, registrar el webhook en pey y aprobar el primer cobro de $10 en su banco (`docs/PILOTO.md` §3–4).
5. Grabar el video siguiendo `docs/VIDEO.md`.

## 4. Riesgos

- CloudFront puede no reenviar `Authorization` a todos los orígenes: el agente también manda `X-Peaje-Authorization`.
- La instancia de la demo descarga imágenes y Docker Compose de Internet al arrancar; si un registro falla, la demo no sube (se ve en `/var/log/peaje402-demo.log`).
- `t4g.small` puede quedarse corta de memoria; por eso el valor por defecto es `t4g.medium`.
- La detección de agentes es cooperativa; no detiene bots que se hacen pasar por navegador.
- Nada se ha probado con dinero real.
