# Peaje 402 · Léeme al despertar

## Abre esto primero (entorno ya encendido y comprobado)

- **Landing + demo 12 pasos:** http://127.0.0.1:8400/
- **Demo interactiva (jurado clásica):** http://127.0.0.1:8400/demo
- **WordPress real (blog *Crónica Regia*):** http://127.0.0.1:8401/
- **Panel real del editor en WordPress:** http://127.0.0.1:8401/wp-admin/admin.php?page=peaje402  
  *(usuario local: `editor_demo` · contraseña local: `Peaje402DemoLocal!`)*
- **Comando único de arranque (si lo apagas o reinicias):** `make demo`  
  *(otros comandos: `make verify`, `make package`, `make demo-reset`, `make demo-stop`, `make preflight`)*
- **Plugin ZIP instalable (v0.2.0):** `dist/peaje-402.zip`  
  `SHA-256: fcf28f7445303702efa8bac49b9b0ed4d79577745a27cc0e134d46cfd10bcab4` (`dist/peaje-402.zip.sha256`)

### Recorrido de 60 segundos (botones exactos en `/demo`)

1. Abre http://127.0.0.1:8400/demo (opcional: pulsa **«Leer artículo como persona (gratis)»** para confirmar HTML completo en el WordPress real sin login ni push).
2. Pulsa **«Dale $10 al agente»** → WordPress responde `HTTP 402` (`$5.00`, esquema `codi-prepaid`) y se crea 1 solicitud CoDi simulada de `$10.00 MXN`.
3. Pulsa **«Aprobar CoDi simulado»** → entrega un webhook firmado Standard Webhooks, acredita `$10.00`, compra Artículo A (`-$5.00`), relee A gratis (`$0.00`), rechaza Artículo C (`$8.00` > tope `$5.00`) y compra Artículo B (`-$5.00`, saldo final `$0.00`), generando la comparación determinista con datos reales extraídos del Markdown.
4. Cambia entre las pestañas **Agente**, **Lector** y **Editor** (clic o flechas de teclado), despliega **«Ver evidencia técnica»** y pulsa **«Descargar recibo (JSON)»**.
5. Pruebas opcionales en la misma pantalla: **«Recuperar recarga sin webhook»**, **«Rechazar CoDi»** → **«Volver a intentar»**, y **«Prueba otro presupuesto»** → **«Presupuesto corto ($5 · tope diario $5)»**.

### Mapa de archivos para cambiar la estética hoy

| Qué quieres cambiar | Archivo |
|---|---|
| **Colores, tipografía, espaciados, radios y estados** | `demo/static/tokens.css` |
| **Todos los textos, botones y mensajes (español MX)** | `demo/static/copy.js` |
| **Layout responsivo (escritorio y móvil)** | `demo/static/styles.css` |
| **Estructura HTML y accesibilidad** | `demo/templates/demo.html` |
| **Estilos del panel admin del plugin WordPress** | `wordpress-plugin/peaje-402/assets/admin.css` |

No necesitas tocar `demo/session_service.py`, `demo/extractor.py`, `backend/` ni `agent/` para rediseñar la estética.

---

## Estado real de entrega

| Nivel | Estado | Detalle |
|---|---|---|
| **Listo para ensayo local** | **SÍ (100% verificado)** | WordPress real + MariaDB + DynamoDB Local + backend + `/demo` + CLI + MCP funcionando con `make demo`. |
| **Listo para publicar (código y paquete)** | **SÍ (verificado sin credenciales)** | `dist/peaje-402.zip` limpio con SHA-256, `make preflight` limpio, CDK sin modo centavos ni secretos en claro, `/dev/pey` excluido, `docs/PILOTO.md` y `docs/CONCURSO.md` listos. |
| **Validado en producción (cobro bancario real)** | **PENDIENTE DE ACCESO AUTORIZADO** | Requiere credenciales AWS (`us-east-2`), llave/webhook pey exclusivos de Peaje 402, dominio HTTPS y tu aprobación bancaria real en celular (`docs/PILOTO.md`). |

---

## Resultados comprobados por suite (0 pruebas omitidas)

| Suite | Resultado | Qué valida |
|---|---|---|
| `pytest backend/tests` | **62 / 62 aprobadas** | Validación estricta de montos en centavos (nunca abona importes ausentes/ilegibles), intención previa al push, eventos tempranos, respuesta ambigua, conciliación tardía sin duplicar, concurrencia atómica en `store.py`, relectura con saldo `$0`, límites `$0` estrictos, distinción `max_topup`/`max_balance`/`daily_cap`/`max_article`, pases revocables `pk_grant_`, registro cerrado por defecto y auditoría de plantilla CDK. |
| `pytest agent/tests` | **12 / 12 aprobadas** | HTTPS obligatorio fuera de loopback, validación de orígenes/sitios permitidos y redirecciones, la llave maestra `pk_agent_` nunca se envía a blogs externos (solo `pk_grant_` revocable), tope `$0`, construcción MCP y frontera datos/instrucciones. |
| `pytest e2e/test_e2e.py` | **6 / 6 aprobadas** | Prueba rápida con `harness.php` (ejecutado en Docker PHP 8.3) + backend local + CLI + `mcp_server`. |
| `pytest e2e/test_mcp_stdio.py` | **1 / 1 aprobada** | Cliente MCP oficial sobre transporte **stdio real** lanzando `peaje402 mcp` con `PEAJE402_HOME` aislado e invocando `peaje_fetch` y `peaje_saldo` contra el WordPress real. |
| `pytest e2e/test_real_wordpress_demo.py` | **8 / 8 aprobadas** | Recorrido completo contra **WordPress real con `dist/peaje-402.zip`**, edición en vivo de un artículo en WordPress comprobando que la comparación cambia, recuperación sin webhook, rechazo/reintento, dos sesiones aisladas en paralelo, escenario `$5/$5` (1 sola fuente sin segundo push), desactivación/reactivación del plugin sin perder datos, panel `wp-admin` sin secretos y ausencia de `/dev/pey/*`. |
| `PHPUnit` (`wordpress:cli-php8.3`) | **25 / 25 aprobadas (82 aserciones)** | Detector (`pk_grant_`, `X-Peaje-Authorization`, `crawler-max-price: 0`), `Peaje402_Gate`, `Peaje402_X402` (`public_api_url`, `post_id`, cabeceras `Cache-Control`/`Vary`), `Peaje402_Markdown`, `Peaje402_Backend::diagnostics()`. |
| `aws-cdk@2 synth` + `make preflight` | **Aprobado** | Plantillas `Peaje402Backend` y `Peaje402DemoWordPress` limpias; cero `DEMO_CENT_MODE`, cero `/dev/pey`, cero secretos en claro (usa SSM SecureString `registration_token_param`). |
| `scripts/verify-browser.py` (Chrome headless) | **Aprobado** | Escritorio (`1280×800`) y móvil (`390×844`): 0 errores de consola, 0 errores HTTP `>= 400`, 0 desborde horizontal, navegación por teclado, 2 sesiones independientes, recarga interrumpida recuperada sin webhook y WordPress real (`wp-admin` + artículo humano). |

**Total automatizado:** **89 pruebas Python + 25 pruebas PHP = 114 pruebas aprobadas**, más preflight CDK y verificación de navegador en escritorio y móvil.

---

## Qué corrió en WordPress real vs. qué fue simulado

- **Ejecutado en WordPress real (NO maqueta):**
  - Instalación limpia y activación desde `dist/peaje-402.zip` en `wordpress:php8.3-apache` + `mariadb:11.4`.
  - Permalinks reales, paso real de `Authorization` en Apache, hooks reales (`template_redirect`, `wp_headers`, `rest_prepare_post`, `the_content_feed`, `admin_menu`, `admin_post_*`).
  - Conexión WordPress → Backend por red interna (`http://backend:8402`) y anuncio público (`http://127.0.0.1:8402`) en `PAYMENT-REQUIRED`.
  - Persistencia en **Amazon DynamoDB Local** real con `TransactWriteItems`.
  - 3 artículos ficticios de Monterrey (*Crónica Regia*): Artículo A (`$5.00`), Artículo B (`$5.00`), Artículo C (`$8.00`).
  - Desactivación y reactivación del plugin sin pérdida de datos; panel real `wp-admin` y Diagnóstico sin secretos.
- **Simulado (siempre etiquetado como «Simulación · sin movimiento de dinero»):**
  - El envío del push CoDi y su aprobación/rechazo/expiración mediante `MockPey` (generando webhooks reales firmados con Standard Webhooks que atraviesan el verificador real del backend, o consulta real `GET /transaction/{id}`).
  - No se tocó ningún teléfono real, cuenta bancaria, cuenta AWS ni portal de pey.

---

## Evidencia reproducible de cifras y capturas

Cifras comprobadas en WordPress, agente, recibo y tabla de movimientos (sin sumar `$10 + $10 = $20`):

| Acción | Resultado real | Saldo |
|---|---|---:|
| Abrir Artículo A como persona | `HTTP 200` HTML completo, `$0.00`, `Vary: User-Agent, Accept, Authorization` | `$0.00` |
| Pedir Artículo A como agente | `HTTP 402`, `crawler-price: 5.00`, esquema `codi-prepaid` | `$0.00` |
| Aprobar recarga CoDi simulada `$10` | 1 solicitud, 1 abono confirmado por webhook firmado | `$10.00` |
| Recibir Artículo A en Markdown | 1 cargo atómico `$5.00` con pase revocable `pk_grant_` | `$5.00` |
| Releer Artículo A | Mismo Markdown, cargo `$0.00`, sin nueva solicitud | `$5.00` |
| Intentar Artículo C (`$8.00`) | Rechazado por tope `$5.00` antes de recargar o gastar | `$5.00` |
| Leer Artículo B (`$5.00`) | 2do cargo atómico sin segunda autorización bancaria | `$0.00` |
| Panel del editor y recibo | 1 recarga `$10.00` (ingreso bancario), `$10.00` consumidos (2 cobradas + 1 relectura), `$0.00` pendiente | `$0.00` |

Capturas saneadas generadas por `scripts/verify-browser.py` en `evidence/`:
- `evidence/demo-desktop-initial.png`
- `evidence/demo-desktop-completed-agent.png`
- `evidence/demo-desktop-editor.png`
- `evidence/demo-mobile-completed.png`
- `evidence/wordpress-article-human.png`
- `evidence/wordpress-admin-panel.png`

---

## Bloqueos externos mínimos (para hoy con acceso autorizado)

1. Credenciales AWS autorizadas en `us-east-2` para ejecutar `cdk deploy` (`docs/PILOTO.md`).
2. Llave de API de pey y secreto de webhook `whsec_...` exclusivos del proyecto Peaje 402.
3. Dominio con HTTPS apuntando al WordPress de prueba/producción.
4. Aprobación de 1 recarga CoDi real de `$10.00 MXN` en tu app bancaria para reemplazar el tramo simulado del video (`docs/CONCURSO.md`).

Rama de trabajo local: `gemini-neon-peaje402` (sin push, PR, despliegue ni cambios fuera de `/Users/alexis/theCode/peaje-402`).
