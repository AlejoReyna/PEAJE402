import json
import sys
from pathlib import Path

import aws_cdk as cdk
from aws_cdk.assertions import Match, Template

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from infra.backend_stack import ROUTES, BackendStack  # noqa: E402


def test_backend_stack_has_no_cent_mode_no_dev_routes_and_no_plaintext_secrets():
    app = cdk.App()
    stack = BackendStack(
        app,
        "T",
        env=cdk.Environment(region="us-east-2"),
        public_url="",
        registration_token_param="/peaje402/prod/registration-token",
        stage_name="prod",
    )
    t = Template.from_stack(stack)
    raw_template = json.dumps(t.to_json())

    # Sin modo de centavos ni rutas de simulación en producción
    assert "DEMO_CENT_MODE" not in raw_template
    assert "/dev/pey" not in raw_template
    assert "PEY_MODE" not in raw_template
    assert "ALLOW_OPEN_REGISTRATION" not in raw_template
    assert "ALLOW_PLAIN_CRYPTO" not in raw_template

    t.has_resource_properties(
        "AWS::Lambda::Function",
        {
            "Runtime": "python3.12",
            "Handler": "handler.handler",
            "Environment": {
                "Variables": Match.object_like({"REGISTRATION_TOKEN_PARAM": "/peaje402/prod/registration-token"})
            },
        },
    )
    t.resource_count_is("AWS::ApiGatewayV2::Route", len(ROUTES))
    t.resource_count_is("AWS::DynamoDB::GlobalTable", 1)
    t.has_resource_properties("AWS::KMS::Key", {"EnableKeyRotation": True})
