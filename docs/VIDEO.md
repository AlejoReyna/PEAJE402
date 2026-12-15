# Guion de video · Peaje 402 (≈ 2:30)

Las escenas marcadas **[BANCO REAL]** necesitan que Alexis haga la operación con su propia app bancaria, con el piloto desplegado y un artículo de $5. Si el piloto no está listo al grabar, usa la demo y di en voz que es simulación (la pantalla ya lo muestra en la franja «Simulación · sin movimiento de dinero»). No muestres datos de la cuenta, el celular completo ni la CLABE.

| Tiempo | Pantalla | Voz (sugerida) |
|---|---|---|
| 0:00–0:12 | Portada de `/demo`: «PEAJE 402 · Las personas leen gratis. Los agentes de IA pagan en pesos con CoDi.» | «Los agentes de IA leen blogs mexicanos todos los días y el editor no ve un peso. Peaje 402 lo cambia sin cobrarle nada a las personas.» |
| 0:12–0:25 | Botón «Leer artículo como persona (gratis)» abre el artículo de Crónica Regia en WordPress | «Una persona abre el artículo: gratis, sin registro, sin muro de pago.» |
| 0:25–0:45 | «Dale $10 a un agente». La caseta: el auto «AGENTE IA» llega, aparece la burbuja 402, el celular muestra la solicitud CoDi | «Un agente pide el mismo artículo. WordPress contesta HTTP 402 con el precio, $5. El agente no tiene saldo, así que el backend en AWS manda una sola solicitud CoDi de $10 al celular de su dueño.» |
| 0:45–1:05 | **[BANCO REAL]** Alexis aprueba el cobro de $10 en su app bancaria (solo la pantalla de aprobación, datos ocultos). En la demo: «Aprobar CoDi simulado» | «El dueño aprueba en su banco. pey confirma el pago con un webhook firmado y el backend lo verifica otra vez contra pey antes de abonar.» |
| 1:05–1:25 | La barrera sube, el auto pasa, llega el Markdown; el panel del agente muestra la comparación de A y B y la relectura gratis | «Con un pase de un solo uso, el agente compra A y B por $5 cada uno. Releer A es gratis. El artículo C cuesta $8, más que su tope de $5, y se queda sin comprar.» |
| 1:25–1:45 | Pestaña Editor: CoDi recibido $10, consumido $10, pendiente $0; recibo descargable | «El editor ve exactamente lo que llegó a su banco: $10. No $20: los cobros por artículo gastan saldo prepagado, no son ingresos nuevos.» |
| 1:45–2:00 | Sección Experimentos: «Probar un agente con pase inventado» → 402, $0, sin contenido | «Un agente que inventa un pase no recibe nada y no paga nada.» |
| 2:00–2:15 | wp-admin: Puesta en marcha con indicadores en verde y el panel del editor; editor de entrada con precio por artículo y bloque de corte | «Para el editor son cinco minutos: subir el ZIP, conectar, pegar su llave de pey y elegir precios.» |
| 2:15–2:30 | `cdk synth` con las dos pilas y el diagrama de `docs/ARQUITECTURA.md` | «Todo se despliega con CDK: API Gateway, Lambda en Python y DynamoDB para el piloto, y una demo pública con HTTPS. Peaje 402: las personas leen gratis, los agentes pagan en pesos.» |

Notas:

- No digas que ChatGPT, Claude u otros bots ya pagan; di «agentes compatibles».
- Di que el esquema es propio sobre HTTP 402 y que no usa blockchain.
- Si muestras la terminal, usa `peaje402 precio <url>` antes de `peaje402 get` para enseñar que el agente revisa el precio sin pagar.
