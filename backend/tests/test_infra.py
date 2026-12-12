import sys
from pathlib import Path

import aws_cdk as cdk
from aws_cdk.assertions import Match, Template

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from infra.backend_stack import ROUTES, BackendStack  # noqa: E402


def test_backend_stack():
    app = cdk.App()
    stack = BackendStack(app, "T", env=cdk.Environment(region="us-east-2"), demo_cent_mode=True,
                         public_url="", registration_token="")
    t = Template.from_stack(stack)
    t.has_resource_properties("AWS::Lambda::Function", {
        "Runtime": "python3.12", "Handler": "handler.handler",
        "Environment": {"Variables": Match.object_like({"DEMO_CENT_MODE": "1"})}})
    t.resource_count_is("AWS::ApiGatewayV2::Route", len(ROUTES))
    t.resource_count_is("AWS::DynamoDB::GlobalTable", 1)
    t.has_resource_properties("AWS::KMS::Key", {"EnableKeyRotation": True})
