from pathlib import Path

import aws_cdk as cdk
from aws_cdk import aws_apigatewayv2 as apigw
from aws_cdk import aws_apigatewayv2_integrations as integrations
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_kms as kms
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_logs as logs
from constructs import Construct

SRC = str(Path(__file__).resolve().parents[1] / "src")

ROUTES = [
    ("GET", "/health"),
    ("POST", "/sites"),
    ("POST", "/sites/me"),
    ("GET", "/sites/me/stats"),
    ("POST", "/agents"),
    ("GET", "/agents/me"),
    ("POST", "/agents/request"),
    ("GET", "/agents/request/{id}"),
    ("POST", "/webhooks/pey/{site_id}"),
    ("POST", "/charge"),
    ("POST", "/unlocked"),
    ("POST", "/readers/request"),
    ("GET", "/readers/request/{id}"),
]


class BackendStack(cdk.Stack):
    def __init__(self, scope: Construct, cid: str, *, demo_cent_mode: bool, public_url: str,
                 registration_token: str, **kwargs):
        super().__init__(scope, cid, **kwargs)

        table = dynamodb.TableV2(
            self, "Table", partition_key=dynamodb.Attribute(name="pk", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="sk", type=dynamodb.AttributeType.STRING),
            billing=dynamodb.Billing.on_demand(), time_to_live_attribute="ttl",
            point_in_time_recovery_specification=dynamodb.PointInTimeRecoverySpecification(
                point_in_time_recovery_enabled=True),
            removal_policy=cdk.RemovalPolicy.RETAIN)

        # Cifra la llave de pey, el secreto HMAC y el secreto de webhook de cada sitio.
        key = kms.Key(self, "SecretsKey", enable_key_rotation=True, alias="alias/peaje402-secrets",
                      description="Peaje 402: llaves de pey y secretos de cada sitio",
                      removal_policy=cdk.RemovalPolicy.RETAIN)

        env = {"TABLE_NAME": table.table_name, "KMS_KEY_ID": key.key_arn,
               "DEMO_CENT_MODE": "1" if demo_cent_mode else "0", "MAX_PUSH_PER_HOUR": "3"}
        if public_url:
            env["PUBLIC_URL"] = public_url
        if registration_token:
            env["REGISTRATION_TOKEN"] = registration_token

        fn = lambda_.Function(
            self, "Api", runtime=lambda_.Runtime.PYTHON_3_12, architecture=lambda_.Architecture.ARM_64,
            handler="handler.handler",
            code=lambda_.Code.from_asset(SRC, exclude=["**/__pycache__", "*.pyc"]),
            memory_size=256, timeout=cdk.Duration.seconds(20), environment=env,
            log_group=logs.LogGroup(self, "ApiLogs", retention=logs.RetentionDays.TWO_WEEKS,
                                    removal_policy=cdk.RemovalPolicy.DESTROY),
            description="Peaje 402: cobro por artículo a agentes con CoDi")
        table.grant_read_write_data(fn)
        key.grant_encrypt_decrypt(fn)

        http_api = apigw.HttpApi(self, "HttpApi", api_name="peaje402", create_default_stage=True)
        integration = integrations.HttpLambdaIntegration("ApiIntegration", fn)
        for method, path in ROUTES:
            http_api.add_routes(path=path, methods=[apigw.HttpMethod(method)], integration=integration)

        stage = http_api.default_stage.node.default_child
        stage.add_property_override("DefaultRouteSettings", {"ThrottlingRateLimit": 20,
                                                             "ThrottlingBurstLimit": 40})

        cdk.CfnOutput(self, "ApiUrl", value=http_api.api_endpoint, description="URL del backend para el plugin")
        cdk.CfnOutput(self, "TableName", value=table.table_name)
