#!/usr/bin/env python3
"""CDK de Peaje 402: HTTP API + Lambda (Python 3.12) + DynamoDB en us-east-2.

  cdk synth                              # solo el backend
  cdk synth -c demo_wordpress=true       # también el WordPress de demo en Lightsail
  cdk deploy -c demo_cent_mode=1         # cobra $0.01 y abona el monto nominal
"""
import aws_cdk as cdk

from infra.backend_stack import BackendStack
from infra.demo_wordpress_stack import DemoWordPressStack

app = cdk.App()
env = cdk.Environment(account=app.node.try_get_context("account"), region="us-east-2")
BackendStack(app, "Peaje402Backend", env=env,
             demo_cent_mode=str(app.node.try_get_context("demo_cent_mode") or "0") == "1",
             public_url=app.node.try_get_context("public_url") or "",
             registration_token=app.node.try_get_context("registration_token") or "")
if str(app.node.try_get_context("demo_wordpress") or "").lower() == "true":
    DemoWordPressStack(app, "Peaje402DemoWordPress", env=env)
cdk.Tags.of(app).add("project", "peaje402")
app.synth()
