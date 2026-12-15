# Seguimiento · Peaje 402 versión final (sin secretos)

Rama: `claude-opus-peaje402-bounty-final` (base: `gemini-neon-peaje402` @ cbc71f4). Modelo: Claude Opus 5.5.
Nada se ha empujado a GitHub, desplegado ni cobrado. Todo corre con simuladores y credenciales sintéticas.

| Fase | Estado | Notas |
|---|---|---|
| 1. Reproducir fallas | COMPLETADO Y VERIFICADO | 10 de 15 regresiones de dinero fallaban en B; 24 pedidos simultáneos → 24 pushes |
| 2. Dinero y seguridad | COMPLETADO Y VERIFICADO | reserva atómica, estados explícitos, pagos retenidos, pase nuevo tras aprobar, credenciales generadas |
| 3. WordPress | COMPLETADO Y VERIFICADO | puesta en marcha, panel completo, precio por artículo, bloque, acciones masivas, descubrimiento |
| 4. Demo híbrida con caseta | COMPLETADO Y VERIFICADO (sin revisión visual) | escenas movidas por eventos reales, prueba de contenido, experimentos |
| 5. CDK (solo synth) | COMPLETADO Y VERIFICADO | `Peaje402Piloto` y `Peaje402DemoPublica` |
| 6. Pruebas visuales | PENDIENTE | sin navegador en este entorno; `make visual` en la Mac de Alexis |
| 7. Documentos y paquete | COMPLETADO | ver `docs/ENTREGA.md` |

## Bitácora
- de87975 regresiones que reproducen las fallas de B.
- 2f08fe2 dinero: reserva atómica, estados explícitos, pagos retenidos.
- 78baf83 plugin cobra solo con el artículo listo; backend sin candados globales ni llave maestra en producción.
- 1d4354e agente: pase nuevo tras aprobar, monto calculado por el backend, destinos privados bloqueados.
- f8d3266 demo con credenciales sintéticas generadas, sin chmod 777.
- 61c234a WordPress: puesta en marcha verificable, panel del editor y precio por artículo.
- cf0fef7 demo híbrida: caseta por eventos reales, prueba de contenido, descubrimiento, consulta de precio.
- 4283e98 CDK: piloto y demo pública.
- 31ff92e revisión visual en 5 tamaños, PHPUnit explícito, evidencia.

## Pruebas (última corrida)
- Python (backend 102 + agente 28 + e2e 19 con WordPress real en Docker): 149 pasan, 0 omitidas.
- PHPUnit: 33 pruebas, 111 aserciones.
- Preflight aprobado; ambas pilas sintetizan sin cuenta AWS.
