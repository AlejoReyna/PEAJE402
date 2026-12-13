# Seguimiento · Peaje 402 versión final (sin secretos)

Rama: `claude-opus-peaje402-bounty-final` (base: `gemini-neon-peaje402` @ cbc71f4). Modelo: Claude Opus 5.5.
Nada se ha empujado a GitHub, desplegado ni cobrado. Todo corre con simuladores y credenciales sintéticas.

| Fase | Estado | Notas |
|---|---|---|
| 1. Reproducir fallas | COMPLETADO Y VERIFICADO | 10 de 15 regresiones de dinero fallaban en B; 24 pedidos simultáneos → 24 pushes |
| 2. Dinero y seguridad | EN CURSO | reserva atómica, máquina de estados, pagos retenidos, pase nuevo tras aprobar, plugin cobra con contenido listo, credenciales de demo generadas |
| 3. WordPress (onboarding, panel, editor) | PENDIENTE | |
| 4. Demo híbrida con caseta | PENDIENTE | |
| 5. CDK demo + producción (synth) | PENDIENTE | |
| 6. Pruebas visuales | PENDIENTE | |
| 7. Docs y paquete | PENDIENTE | |

## Bitácora
- de87975 regresiones que reproducen las fallas de B.
- 2f08fe2 dinero: reserva atómica, estados explícitos, pagos retenidos.
- 78baf83 plugin cobra solo con el artículo listo; backend sin candados globales ni llave maestra en producción.
- 1d4354e agente: pase nuevo tras aprobar, monto calculado por el backend, destinos privados bloqueados; plugin protege REST/listados/extractos.
- f8d3266 demo con credenciales sintéticas generadas, sin chmod 777.

## Pruebas (última corrida)
- Python (backend + agente + e2e con WordPress real en Docker): 131 pasan, 0 omitidas.
- PHPUnit: 30 pruebas, 98 aserciones.
