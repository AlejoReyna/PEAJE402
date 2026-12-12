=== Peaje 402 ===
Contributors: alexisreyna
Tags: ai, crawlers, paywall, codi, payments
Requires at least: 6.2
Tested up to: 6.7
Requires PHP: 7.4
Stable tag: 0.1.0
License: GPLv2 or later

Cobra en pesos por artículo a los agentes de IA que leen tu blog, con CoDi vía pey.

== Description ==

* Los agentes de IA (GPTBot, ClaudeBot, PerplexityBot…) reciben un HTTP 402 con el precio en formato x402 v2 y los encabezados `crawler-price` de Cloudflare.
* El agente paga desde un bolsillo prepagado por sitio que su dueño carga con un push CoDi. El dinero cae en tu CLABE con tu propia llave de pey.
* Con su llave, el agente recibe el artículo limpio en Markdown (o JSON).
* Google y Bing pasan gratis. Tus lectores no ven nada distinto, salvo que actives el modo "agentes y personas".
* Panel con lo que entró por agentes y por lectores, y precio por artículo.

== Installation ==

1. Sube el .zip en Plugins > Añadir nuevo.
2. Abre Peaje 402 > Configuración, pega tu llave de pey, elige precio y pulsa "Conectar mi sitio".
3. Prueba: `curl -i -H "Accept: text/markdown" https://tu-blog/un-articulo`.

== Notes ==

Si usas un caché de página completa, excluye las peticiones con `Authorization`, `Accept: text/markdown` o `application/json` y los user agents de agentes, o sírvelos sin caché.
