=== Peaje 402 ===
Contributors: alexisreyna
Tags: ai, crawlers, paywall, codi, payments
Requires at least: 6.2
Tested up to: 6.7
Requires PHP: 7.4
Stable tag: 0.2.0
License: GPLv2 or later

Cobra en pesos por artículo a agentes de IA compatibles mediante HTTP 402 (esquema codi-prepaid) y CoDi vía pey. Las personas leen gratis por defecto.

== Description ==

* Los agentes de IA compatibles que solicitan un artículo en Markdown o JSON reciben HTTP 402 con el esquema propio `codi-prepaid` (inspirado en x402) y el encabezado `crawler-price`.
* El cliente del agente paga desde un bolsillo prepagado exclusivo para este sitio, recargado mediante CoDi (pey) con aprobación del dueño del agente. El dinero llega a la CLABE del editor con su propia llave de pey.
* Tras el pago verificado, el agente recibe el artículo limpio en Markdown o JSON usando un pase efímero y revocable (`pk_grant_`). Releer un artículo ya pagado cuesta $0.00.
* Buscadores como Googlebot y Bingbot pasan gratis. Las personas leen gratis en HTML completo por defecto.
* Incluye panel del editor (recargas CoDi, lecturas cobradas, relecturas gratis y saldo pendiente de consumo), precios por artículo y diagnóstico de conexión sin exponer secretos.

== External Services ==

Este plugin se comunica con el backend de Peaje 402 que configure el administrador (para verificar pases de agente, registrar cobros, consultar estadísticas y diagnóstico) y, a través de dicho backend, con el API de pey (`https://api.pey.mx`) para iniciar y confirmar cobros CoDi. WordPress no almacena la llave de pey en texto plano; el backend la cifra con KMS.

== Installation ==

1. Sube `peaje-402.zip` en Plugins > Añadir nuevo > Subir plugin y actívalo.
2. Abre Peaje 402 > Configuración, ingresa tu llave de pey, el backend de Peaje 402 y tu token de registro, y pulsa "Conectar mi sitio".
3. Verifica la conexión en Diagnóstico y prueba como agente: `curl -i -H "Accept: text/markdown" https://tu-blog/un-articulo/`.

== Notes ==

* Clasificación: la detección de agentes por cabeceras es heurística y orientada a agentes cooperativos; no garantiza que cualquier bot no configurado pague automáticamente.
* Caché: Peaje 402 envía `Vary: User-Agent, Accept, Authorization` en artículos con precio y `Cache-Control: no-store` en respuestas 402/pagadas. Si usas un caché de página completa (CDN o plugin), excluye peticiones con `Authorization`, `Accept: text/markdown` o `application/json`.
* Feeds y REST: para artículos de pago, la API REST y los feeds RSS sirven únicamente un resumen breve.
* Reversión: desactivar el plugin conserva la configuración y precios por artículo; eliminarlo borra opciones y metadatos mediante `uninstall.php`.
