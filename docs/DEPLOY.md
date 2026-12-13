# Desplegar Peaje 402 con AWS CDK

Todo el proyecto se despliega con CDK, en dos pilas independientes de `backend/app.py`:

| Pila | Para qué | Qué crea |
|---|---|---|
| `Peaje402Piloto` | Backend productivo con pey real | API Gateway HTTP, Lambda Python 3.12 (ARM64), DynamoDB, KMS con rotación, permiso de lectura a un parámetro SSM |
| `Peaje402DemoPublica` | Demo pública para el jurado, sin dinero | VPC con una subred pública, EC2 t4g.medium (Amazon Linux 2023), CloudFront con HTTPS, rol mínimo, un parámetro SSM con el dominio |

> Nada de esto se ha desplegado. Hasta hoy solo se ha corrido `cdk synth` con contexto sintético. Desplegar necesita la autorización de Alexis, su cuenta de AWS y, para el piloto, una llave de pey.

## 1. Requisitos

- Cuenta de AWS con permiso para CloudFormation en `us-east-2`, y la CLI de AWS configurada con un perfil propio.
- Node 18 o más nuevo y Python 3.12.
- `python3 -m venv .venv && .venv/bin/pip install -r backend/requirements-dev.txt` (o `make demo`, que lo prepara).

## 2. Verificar sin credenciales

```bash
make preflight      # ZIP + SHA-256, cdk synth de ambas pilas con -c sintetico=true, auditoría de la plantilla y pruebas
make test-cdk       # solo la síntesis
```

## 3. Bootstrap (una vez por cuenta y región)

```bash
cd backend
npx aws-cdk@2 bootstrap aws://<CUENTA>/us-east-2
```

## 4. Piloto productivo (`Peaje402Piloto`)

```bash
# Token de registro de sitios, como SecureString (nunca como -c en claro)
aws ssm put-parameter --region us-east-2 --name /peaje402/piloto/registro \
  --type SecureString --value "$(openssl rand -hex 24)"

cd backend
npx aws-cdk@2 deploy Peaje402Piloto \
  -c entorno=piloto \
  -c account=<CUENTA> \
  -c registration_token_param=/peaje402/piloto/registro
curl -fsS "<ApiUrl>/health"     # debe decir "environment": "production" y "simulation": false
```

Después sigue `docs/PILOTO.md` para conectar el WordPress, registrar el webhook en pey y hacer el primer cobro de $10.

## 5. Demo pública (`Peaje402DemoPublica`)

1. Busca el id de la lista de prefijos de CloudFront de la región (es pública y administrada por AWS):

   ```bash
   aws ec2 describe-managed-prefix-lists --region us-east-2 \
     --filters Name=prefix-list-name,Values=com.amazonaws.global.cloudfront.origin-facing \
     --query 'PrefixLists[0].PrefixListId' --output text
   ```

2. Despliega:

   ```bash
   cd backend
   npx aws-cdk@2 deploy Peaje402DemoPublica \
     -c entorno=demo \
     -c account=<CUENTA> \
     -c cloudfront_prefix_list_id=pl-xxxxxxxx
   ```

3. La salida `DemoUrl` es `https://<id>.cloudfront.net/demo`. La instancia tarda unos 5 a 10 minutos en instalar Docker, construir el backend, instalar WordPress con el plugin y sembrar Crónica Regia. El avance queda en `/var/log/peaje402-demo.log` (entra con `aws ssm start-session --target <InstanceId>`; no hay SSH).

Qué corre dentro (archivo `deploy/cloud-demo/docker-compose.cloud.yml`): MariaDB, DynamoDB Local, el backend con pey simulado, WordPress real con el plugin instalado desde el ZIP, la app `/demo` y nginx con límites por visitante. Las credenciales se generan al azar en la instancia. Las rutas `/_sim` y `/dev` responden 404 desde fuera.

Se probó en Docker local con un dominio de prueba: salud, `/demo`, WordPress, descubrimiento y bloqueo de rutas de simulación responden como se espera. El recorrido completo del agente a través de CloudFront no se ha probado porque requiere el despliegue.

## 6. Costos

No se tomaron precios en vivo de AWS: la página de precios de EC2 no muestra las tarifas en texto. Antes de desplegar, calcula en [calculator.aws](https://calculator.aws/) estos conceptos para `us-east-2`:

- **Demo pública (fija mientras esté encendida):** una instancia `t4g.medium` Linux bajo demanda, 20 GB de EBS gp3, una IPv4 pública, transferencia y peticiones de CloudFront (bajo para un jurado; CloudFront tiene un plan gratuito de tarifa fija), y una Lambda del recurso personalizado que corre una vez. Para ahorrar, usa `-c demo_instance_type=t4g.small` (2 GB de memoria; justo para MariaDB y WordPress) y destruye la pila al terminar la evaluación con `npx aws-cdk@2 destroy Peaje402DemoPublica`.
- **Piloto (por uso):** peticiones de API Gateway HTTP, invocaciones y GB-segundo de Lambda ARM, lecturas y escrituras bajo demanda de DynamoDB y su almacenamiento con PITR, una llave KMS al mes más sus llamadas, y logs de CloudWatch (2 semanas). Con tráfico de piloto (cientos de lecturas) el costo es bajo, pero confírmalo en la calculadora.

## 7. Retirar

```bash
npx aws-cdk@2 destroy Peaje402DemoPublica      # borra todo lo de la demo
npx aws-cdk@2 destroy Peaje402Piloto           # la tabla y la llave KMS se conservan (RETAIN) por contabilidad
```
