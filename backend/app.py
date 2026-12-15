#!/usr/bin/env python3
"""CDK de Peaje 402 (us-east-2). Dos entornos, cada uno en su propia pila:

  Peaje402Piloto       Piloto productivo: HTTP API + Lambda Python 3.12 + DynamoDB + KMS + SSM.
                       pey real, registro cerrado, sin rutas de simulación.
  Peaje402DemoPublica  Demo pública para el jurado: CloudFront (HTTPS) + una instancia EC2 con
                       WordPress real, la página /demo y el backend con pey simulado y datos sintéticos.

Elegir entorno con -c entorno=piloto | demo | todos (por omisión: todos).

  cdk synth -c sintetico=true                         # sin cuenta AWS ni credenciales (pruebas y CI)
  cdk synth -c account=123456789012 \\
            -c cloudfront_prefix_list_id=pl-xxxxxxxx \\
            -c registration_token_param=/peaje402/piloto/registro

Nunca pases secretos en claro por argumentos -c. Las llaves de pey se registran desde el plugin
y se guardan cifradas con KMS; el token de registro vive en SSM SecureString.
"""
import aws_cdk as cdk

from infra.backend_stack import BackendStack
from infra.demo_public_stack import DemoPublicStack

SYNTHETIC_ACCOUNT = "111111111111"
SYNTHETIC_PREFIX_LIST = "pl-00000000"


def ctx(app: cdk.App, name: str, default: str = "") -> str:
    value = app.node.try_get_context(name)
    return default if value is None else str(value)


app = cdk.App()
synthetic = ctx(app, "sintetico").lower() == "true"
entorno = ctx(app, "entorno", "todos").lower()
if entorno not in {"piloto", "demo", "todos"}:
    raise SystemExit("entorno debe ser piloto, demo o todos")

account = ctx(app, "account") or (SYNTHETIC_ACCOUNT if synthetic else None)
env = cdk.Environment(account=account, region="us-east-2")

if entorno in {"piloto", "todos"}:
    pilot = BackendStack(
        app,
        "Peaje402Piloto",
        env=env,
        public_url=ctx(app, "public_url"),
        registration_token_param=ctx(app, "registration_token_param"),
        stage_name="piloto",
        description="Peaje 402 piloto productivo: cobro por artículo a agentes con CoDi (pey real)",
    )
    cdk.Tags.of(pilot).add("stage", "piloto")

if entorno in {"demo", "todos"}:
    prefix_list = ctx(app, "cloudfront_prefix_list_id") or (SYNTHETIC_PREFIX_LIST if synthetic else "")
    if not prefix_list:
        raise SystemExit(
            "Falta -c cloudfront_prefix_list_id=pl-… (lista administrada "
            "com.amazonaws.global.cloudfront.origin-facing de us-east-2), o usa -c sintetico=true para solo sintetizar."
        )
    demo = DemoPublicStack(
        app,
        "Peaje402DemoPublica",
        env=env,
        cloudfront_prefix_list_id=prefix_list,
        instance_type=ctx(app, "demo_instance_type", "t4g.medium"),
        description="Peaje 402 demo pública: simulación con datos sintéticos, sin movimiento de dinero",
    )
    cdk.Tags.of(demo).add("stage", "demo")

cdk.Tags.of(app).add("project", "peaje402")
app.synth()
