#!/usr/bin/env python3
"""CDK de Peaje 402: HTTP API + Lambda (Python 3.12) + DynamoDB en us-east-2.

  cdk synth                                                           # solo el backend productivo
  cdk synth -c demo_wordpress=true                                    # también WordPress de prueba en Lightsail
  cdk synth -c registration_token_param=/peaje402/prod/reg-token      # registro protegido por SSM SecureString

Nunca pases secretos en claro por argumentos `-c` ni en variables de plantilla.
"""
import aws_cdk as cdk

from infra.backend_stack import BackendStack
from infra.demo_wordpress_stack import DemoWordPressStack

app = cdk.App()
env = cdk.Environment(account=app.node.try_get_context("account"), region="us-east-2")
stage_name = str(app.node.try_get_context("stage") or "prod")
BackendStack(
    app,
    "Peaje402Backend",
    env=env,
    public_url=app.node.try_get_context("public_url") or "",
    registration_token_param=app.node.try_get_context("registration_token_param") or "",
    stage_name=stage_name,
)
if str(app.node.try_get_context("demo_wordpress") or "").lower() == "true":
    DemoWordPressStack(app, "Peaje402DemoWordPress", env=env)
cdk.Tags.of(app).add("project", "peaje402")
cdk.Tags.of(app).add("stage", stage_name)
app.synth()
