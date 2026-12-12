# Desplegar Peaje 402

Pasos para llevar Peaje 402 de este repositorio a AWS y a un WordPress real. Nada de esto se ha corrido todavía: el código se probó con mocks, `cdk synth` y pruebas locales.

Las llaves (AWS, pey, webhook) nunca van en un chat ni en git. Van en tu terminal, en el asistente del plugin o en variables de entorno.

## 1. Repositorio privado

```bash
cd peaje-402
git remote add origin git@github.com:<tu-usuario>/peaje-402.git   # repo privado, créalo primero en GitHub
git push -u origin main
```

## 2. Lo que necesitas de pey

- **Llave de API** del proyecto con el que vas a cobrar (la del dueño del blog).
- **Secreto del webhook** (`whsec_...`). Es opcional: sin él, el backend confirma cada pago consultando a pey, pero tarda unos segundos más.
- **bankAccountId**: solo si tu cuenta de pey tiene más de una cuenta bancaria y quieres elegir cuál recibe.

## 3. Desplegar el backend en AWS

Con credenciales de AWS configuradas en tu terminal (`aws configure` o `AWS_PROFILE`), en `us-east-2`:

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
npx aws-cdk@2 bootstrap aws://<cuenta>/us-east-2          # solo la primera vez en la cuenta

# demo: cada push cobra 1 centavo real y abona el monto completo
npx aws-cdk@2 deploy Peaje402Backend -c demo_cent_mode=1 -c registration_token="$(openssl rand -hex 16)"
```

- Guarda el `registration_token` que generaste: el asistente del plugin lo pide para dar de alta un blog. Sin él, cualquiera podría registrar sitios en tu backend. Queda como variable de entorno del Lambda.
- Copia la salida `ApiUrl`: es la URL del backend.
- Prueba: `curl <ApiUrl>/health` debe responder `{"ok": true, "demo_cent_mode": true}`.
- Para cobrar montos reales, despliega otra vez sin `-c demo_cent_mode=1`.

## 4. WordPress de demo (opcional)

Si no tienes un blog a la mano, el mismo CDK crea uno en Lightsail con la imagen de WordPress de Bitnami:

```bash
npx aws-cdk@2 deploy Peaje402DemoWordPress -c demo_wordpress=true
```

- La salida `WordPressIp` es la IP fija del blog.
- La contraseña del admin (usuario `user`) está en el servidor: `ssh bitnami@<ip> cat bitnami_application_password`, con la llave SSH de Lightsail de us-east-2.
- Para HTTPS, apunta un dominio a esa IP y corre `sudo /opt/bitnami/bncert-tool` en el servidor.
- Publica 2 o 3 artículos con texto real para la demo.

## 5. Instalar el plugin

```bash
bash scripts/zip-plugin.sh        # arma dist/peaje-402.zip
```

En WordPress: Plugins > Añadir nuevo > Subir plugin > `peaje-402.zip` > Activar. Luego abre **Peaje 402** en el menú:

1. **Tu cuenta de pey**: la llave y, si los tienes, el secreto del webhook y el bankAccountId.
2. **Precio y modo**: precio por artículo, si cobras solo a agentes o también a humanos, el bolsillo sugerido y cuántos párrafos se ven gratis.
3. **Conectar**: la `ApiUrl` y el `registration_token`. Al conectar, el panel muestra la URL del webhook.

## 6. Webhook en pey

En el portal de pey, registra la URL que muestra el panel (`<ApiUrl>/webhooks/pey/site_...`) para los eventos `codi.pn.payment_received`. Si pey te da el secreto al registrarlo, pégalo en Peaje 402 > Credenciales.

## 7. Probar con un agente

```bash
pip install -e "agent[mcp]"
peaje402 init --celular <10 dígitos> --api <ApiUrl> --tope-articulo 10 --bolsillo 50 --tope-dia 200
peaje402 get https://<tu-blog>/<articulo>/
```

Te llega un push de CoDi al celular. Al aprobarlo en tu app del banco se abona el bolsillo y el artículo llega en markdown. La segunda lectura del mismo artículo es gratis, y otros artículos se pagan solos del bolsillo.

Desde Claude Code: `claude mcp add peaje -- peaje402 mcp`, y pídele que lea el artículo.

## 8. Video

Guion corto sugerido (2 a 3 minutos):

1. El dueño del blog instala el plugin y lo conecta en 3 pasos.
2. Una persona abre el artículo en el navegador: lo lee gratis.
3. Claude Code pide el mismo artículo: recibe el 402 con el precio.
4. Llega el push de CoDi al celular, se aprueba, y Claude recibe el artículo.
5. Claude lee otro artículo y lo paga solo del bolsillo, sin otro push.
6. El panel de WordPress muestra el ingreso y el movimiento.

## Antes de cobrar con CoDi real

El paso 7 manda un push real y cobra dinero (1 centavo con `demo_cent_mode=1`). Hazlo tú, con tu celular, cuando todo lo anterior esté listo.
