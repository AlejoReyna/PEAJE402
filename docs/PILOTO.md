# Guía de piloto productivo · Peaje 402

Esta guía separa estrictamente los tres entornos y deja el camino técnico listo para que el agente o desarrollador que reciba acceso productivo autorizado mañana pueda desplegar y ejecutar el primer cobro CoDi real sin improvisar.

> **Regla de seguridad:** ningún script local (`make demo`, `make verify`, `make preflight`) despliega recursos en AWS ni envía cobros CoDi reales. La conexión a producción y el primer pago real se ejecutan únicamente tras autorización explícita.

---

## 1. Separación de entornos

| Entorno | WordPress | Backend / Persistencia | pey / CoDi | Rutas de simulación |
|---|---|---|---|---|
| **1. Ensayo local aislado (`make demo`)** | Docker (`127.0.0.1:8401`) | Local Python + DynamoDB Local (`127.0.0.1:8402`) | `MockPey` (sin dinero) | Solo control interno `/_sim/*` en loopback (`DEMO` nunca expone `/dev/pey`) |
| **2. WordPress de prueba / staging** | Instancia aislada con HTTPS (`stage=staging`) | Stack CDK `Peaje402Backend` con `stage=staging` y tabla DynamoDB propia | Llave de pruebas/piloto del proyecto | **Excluidas por completo** |
| **3. Producción (`stage=prod`)** | Blog WordPress real con HTTPS | Stack CDK `Peaje402Backend` (`stage=prod`), KMS + DynamoDB propia | Llave productiva exclusiva de Peaje 402 en pey | **Excluidas por completo** |

No compartas llaves de pey, tablas DynamoDB ni secretos de webhook con Clabe402, Tarjetitas ni Monetta.

---

## 2. Verificación previa sin credenciales (ya lista)

Antes de pedir acceso productivo, corre:

```bash
make preflight
```

Esto verifica sin tocar AWS ni pey:
- Integridad y checksum SHA-256 de `dist/peaje-402.zip`.
- Ausencia de credenciales reales en `.env.production.example`.
- Síntesis limpia de CDK (`stage=prod`) sin `DEMO_CENT_MODE`, sin `/dev/pey`, sin `PEY_MODE` y sin secretos en texto plano en CloudFormation.
- Pruebas de seguridad del backend, agente y plantilla CDK.

---

## 3. Despliegue productivo (requiere autorización y credenciales AWS + pey)

### 3.1 Crear el token de registro en AWS SSM Parameter Store (SecureString)

El registro de sitios (`POST /sites`) queda **cerrado por defecto** en producción. Guarda el token en SSM en `us-east-2` (nunca lo pases en claro como `-c` de CDK):

```bash
REG_TOKEN="$(openssl rand -hex 24)"
aws ssm put-parameter \
  --region us-east-2 \
  --name /peaje402/prod/registration-token \
  --type SecureString \
  --value "$REG_TOKEN"
```

### 3.2 Desplegar el backend con AWS CDK

```bash
cd backend
source ../.venv/bin/activate
npx aws-cdk@2 bootstrap aws://<CUENTA_AWS>/us-east-2   # solo primera vez
npx aws-cdk@2 deploy Peaje402Backend \
  -c stage=prod \
  -c registration_token_param=/peaje402/prod/registration-token
```

Comprueba salud (debe mostrar `"environment": "production"` y `"simulation": false`):

```bash
curl -fsS "<ApiUrl>/health"
```

### 3.3 WordPress con HTTPS y plugin ZIP

1. Si usas Lightsail: `npx aws-cdk@2 deploy Peaje402DemoWordPress -c demo_wordpress=true`, apunta un dominio al IP estático y habilita HTTPS con `sudo /opt/bitnami/bncert-tool`.
2. Comprueba que Apache/Nginx pasa el encabezado `Authorization` a PHP (en Apache `.htaccess`: `SetEnvIf Authorization "(.*)" HTTP_AUTHORIZATION=$1`).
3. En WordPress (`https://<tu-dominio>/wp-admin`): **Plugins > Añadir nuevo > Subir plugin** → sube `dist/peaje-402.zip` (verifica su SHA-256 contra `dist/peaje-402.zip.sha256`) y actívalo.
4. En **Peaje 402 > Configuración**:
   - Pega la llave de API de pey exclusiva de Peaje 402.
   - Deja modo **Solo agentes de IA compatibles** (las personas leen gratis).
   - Precio por artículo `$5.00`, recarga sugerida `$10.00`.
   - Backend: `<ApiUrl>` (HTTPS) y Token de registro (`$REG_TOKEN`).
   - Pulsa **Conectar mi sitio**.

### 3.4 Registrar webhook específico del proyecto en pey

1. En el portal de pey del proyecto Peaje 402, registra exactamente la URL que muestra el plugin:
   `<ApiUrl>/webhooks/pey/<site_id>`
2. Suscribe al menos `codi.pn.payment_received` (y opcionalmente `codi.pn.payment_rejected` / `codi.pn.payment_expired`).
3. Copia el secreto `whsec_...` que entrega pey y guárdalo en **Peaje 402 > Configuración > Credenciales de pey**.
4. Pulsa **Probar conexión** en la caja de **Diagnóstico de conexión** y verifica:
   - Estado del backend: `Conectado (HTTP 200)`
   - Entorno: `Producción`
   - Webhook configurado: `Sí`

### 3.5 Reglas de caché en producción

El plugin envía `Vary: User-Agent, Accept, Authorization` en artículos con precio y `Cache-Control: no-store, no-cache, must-revalidate, private` en respuestas 402/pagadas. Si hay Cloudflare o caché de página completa delante de WordPress, configura una regla de exclusión de caché cuando exista encabezado `Authorization`, `Accept: text/markdown` o `Accept: application/json`.

---

## 4. Protocolo del piloto CoDi real ($10 MXN exactos)

El abono siempre coincide centavo a centavo con el pago verificado (no existe modo de un centavo):

1. Publica 3 artículos reales con precios `$5.00` (A), `$5.00` (B) y `$8.00` (C).
2. Inicializa el cliente del agente en un directorio aislado y restringido al dominio HTTPS del blog:
   ```bash
   export PEAJE402_HOME="$(mktemp -d)"
   .venv/bin/peaje402 init \
     --celular <TU_CELULAR_10_DIGITOS> \
     --api "<ApiUrl>" \
     --tope-articulo 5 \
     --bolsillo 10 \
     --saldo-maximo 10 \
     --tope-dia 10 \
     --origen-permitido "https://<tu-dominio>" \
     --sitio-permitido "<site_id>"
   ```
3. Verifica con navegador que A abre completo gratis (`$0`).
4. Ejecuta `.venv/bin/peaje402 get "https://<tu-dominio>/<articulo-a>/"` → llega 1 push CoDi real por **$10.00 MXN**, apruébalo en la app bancaria → entrega Markdown de A (`-$5.00`, saldo `$5.00`).
5. Relee A → `$0.00`, sin nuevo push (saldo `$5.00`).
6. Intenta C (`$8.00`) → rechazado por tope `$5.00` antes de recargar o gastar (saldo `$5.00`).
7. Lee B (`$5.00`) → entrega Markdown sin segundo push (saldo `$0.00`).
8. Verifica coincidencia exacta en: app bancaria (`$10.00`), `.venv/bin/peaje402 saldo` (`$0.00`, gastado hoy `$10.00`) y **Peaje 402 > Panel del editor** en WordPress (1 recarga `$10.00`, 2 lecturas cobradas `$10.00`, 1 relectura gratis `$0.00`, saldo pendiente `$0.00`).

---

## 5. Operación: conciliar, detener y revertir

- **Conciliar pago tardío o webhook perdido:**
  - Automático al consultar `GET /agents/request/{id}` mientras está `PENDING`.
  - Si expiró antes de confirmarse en el banco: `POST /agents/request/{id}/reconcile` con el `Authorization: Bearer <agent_key>` del agente (o entrega del webhook tardío); el crédito es idempotente por `transactionId` y jamás duplica saldo.
  - Si pey devuelve datos incompletos o importe distinto, la solicitud queda en `NEEDS_REVIEW` o `AMOUNT_MISMATCH` sin abonar.
- **Cerrar registro de nuevos sitios tras conectar el blog:**
  - Elimina o rota el parámetro SSM `/peaje402/prod/registration-token` después de dar de alta el sitio; `POST /sites` responderá `401 registration_closed`.
- **Detener cobros en WordPress sin perder datos:**
  - Desactiva el plugin en **Plugins** (conserva opciones, `site_id` y precios) o pulsa **Desconectar este sitio** en **Peaje 402 > Configuración**.
- **Reversión completa:**
  - Eliminar el plugin desde WordPress ejecuta `uninstall.php` y limpia `peaje402_settings`, `peaje402_site_secret` y `_peaje402_price`.
  - En AWS, la tabla DynamoDB y la llave KMS tienen `RemovalPolicy.RETAIN` por seguridad contable; para retirar el stack, revoca primero la llave de pey y elimina recursos manualmente si ya no se requiere historial.
