# Desplegar Peaje 402 en AWS y WordPress real

> Para el ensayo local aislado sin AWS ni pey, usa `make demo` en la raíz del repositorio.  
> Para la lista completa de verificación previa, separación de entornos, conciliación y reversión, consulta [docs/PILOTO.md](PILOTO.md).

Las llaves (AWS, pey, webhook, token de registro) **nunca** van en git, ni en un chat, ni en argumentos `-c` de CDK que terminen en CloudFormation.

## 1. Requisitos

- Cuenta AWS en `us-east-2` con credenciales autorizadas en tu terminal.
- Llave de API de pey exclusiva para el proyecto Peaje 402 y (recomendado) secreto de webhook `whsec_...`.
- Un WordPress real con **HTTPS** (propio o el stack opcional `Peaje402DemoWordPress` en Lightsail).

## 2. Verificación local sin credenciales (`preflight`)

```bash
make preflight
```

Confirma que `dist/peaje-402.zip` está limpio con checksum SHA-256, que `.env.production.example` no tiene secretos y que la plantilla CDK productiva no contiene modo centavos ni rutas de simulación.

## 3. Guardar el token de registro en SSM SecureString

El registro de sitios (`POST /sites`) queda cerrado por defecto en producción:

```bash
REG_TOKEN="$(openssl rand -hex 24)"
aws ssm put-parameter \
  --region us-east-2 \
  --name /peaje402/prod/registration-token \
  --type SecureString \
  --value "$REG_TOKEN"
```

## 4. Desplegar el backend con AWS CDK

```bash
cd backend
source ../.venv/bin/activate
npx aws-cdk@2 bootstrap aws://<CUENTA>/us-east-2   # solo la primera vez
npx aws-cdk@2 deploy Peaje402Backend \
  -c stage=prod \
  -c registration_token_param=/peaje402/prod/registration-token
```

Comprueba salud:

```bash
curl -fsS "<ApiUrl>/health"
# {"ok": true, "environment": "production", "simulation": false, "simulation_label": "", "registration_open": false}
```

## 5. WordPress de prueba en Lightsail (opcional)

```bash
npx aws-cdk@2 deploy Peaje402DemoWordPress -c demo_wordpress=true
```

Apunta un dominio a `WordPressIp` y activa HTTPS con `sudo /opt/bitnami/bncert-tool`.

## 6. Instalar el plugin ZIP y conectar

```bash
make package   # genera dist/peaje-402.zip y dist/peaje-402.zip.sha256
```

1. En WordPress: **Plugins > Añadir nuevo > Subir plugin** → selecciona `dist/peaje-402.zip` → **Activar**.
2. Abre **Peaje 402 > Configuración**:
   - **Tu cuenta de pey:** llave de pey del proyecto (el backend la cifra con KMS; WordPress no la guarda).
   - **Precio y modo:** `$5.00` por artículo, modo **Solo agentes de IA compatibles** (las personas leen gratis), recarga sugerida `$10.00`.
   - **Conectar:** `<ApiUrl>` (HTTPS) y el token `$REG_TOKEN`.
3. Registra en el portal de pey la URL de webhook que muestra el panel (`<ApiUrl>/webhooks/pey/<site_id>`) para `codi.pn.payment_received` y pega el secreto `whsec_...` en **Credenciales de pey**.
4. Pulsa **Probar conexión** en **Diagnóstico de conexión**.

## 7. Probar con el cliente del agente y MCP

```bash
pip install -e "agent[mcp]"
export PEAJE402_HOME="$HOME/.peaje402-prod"
peaje402 init \
  --celular <10_DIGITOS> \
  --api "<ApiUrl>" \
  --tope-articulo 5 \
  --bolsillo 10 \
  --saldo-maximo 10 \
  --tope-dia 10 \
  --origen-permitido "https://<tu-blog>" \
  --sitio-permitido "<site_id>"

peaje402 get "https://<tu-blog>/<articulo>/"
peaje402 saldo
```

Para conectarlo a un cliente MCP local (por ejemplo Claude Code):

```bash
claude mcp add peaje -- peaje402 mcp
```

## 8. Primer cobro CoDi real

En producción cada abono coincide exactamente con el importe CoDi verificado en centavos enteros (por ejemplo, `$10.00 MXN` → dos lecturas de `$5.00 MXN` → saldo `$0.00`). Ejecuta el piloto real siguiendo [docs/PILOTO.md](PILOTO.md) únicamente tras contar con autorización explícita.
