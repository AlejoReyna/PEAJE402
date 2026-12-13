from pathlib import Path

import aws_cdk as cdk
from aws_cdk import aws_apigatewayv2 as apigw
from aws_cdk import aws_apigatewayv2_integrations as integrations
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_iam as iam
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
    ("GET", "/sites/me/diagnostics"),
    ("GET", "/sites/me/review"),
    ("POST", "/sites/me/review/{id}/reconcile"),
    ("POST", "/agents"),
    ("GET", "/agents/me"),
    ("POST", "/agents/grants"),
    ("POST", "/agents/grants/{id}/revoke"),
    ("POST", "/agents/request"),
    ("GET", "/agents/request/{id}"),
    ("POST", "/agents/request/{id}/reconcile"),
    ("POST", "/agents/request/{id}/cancel"),
    ("POST", "/webhooks/pey/{site_id}"),
    ("POST", "/charge"),
    ("POST", "/unlocked"),
    ("POST", "/readers/request"),
    ("GET", "/readers/request/{id}"),
]


class BackendStack(cdk.Stack):
    def __init__(
        self,
        scope: Construct,
        cid: str,
        *,
        public_url: str = "",
        registration_token_param: str = "",
        stage_name: str = "prod",
        **kwargs,
    ):
        super().__init__(scope, cid, **kwargs)

        table = dynamodb.TableV2(
            self,
            "Table",
            partition_key=dynamodb.Attribute(name="pk", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="sk", type=dynamodb.AttributeType.STRING),
            billing=dynamodb.Billing.on_demand(),
            time_to_live_attribute="ttl",
            point_in_time_recovery_specification=dynamodb.PointInTimeRecoverySpecification(
                point_in_time_recovery_enabled=True
            ),
            removal_policy=cdk.RemovalPolicy.RETAIN,
        )

        # Cifra la llave de pey, el secreto HMAC y el secreto de webhook de cada sitio.
        key = kms.Key(
            self,
            "SecretsKey",
            enable_key_rotation=True,
            alias=f"alias/peaje402-{stage_name}-secrets",
            description=f"Peaje 402 ({stage_name}): llaves de pey y secretos de cada sitio",
            removal_policy=cdk.RemovalPolicy.RETAIN,
        )

        # Sin secretos en texto plano ni modo de centavos en producción.
        # El registro de sitios queda cerrado por defecto salvo que exista el parámetro SSM SecureString.
        env = {
            "TABLE_NAME": table.table_name,
            "KMS_KEY_ID": key.key_arn,
            "MAX_PUSH_PER_HOUR": "3",
        }
        if public_url:
            env["PUBLIC_URL"] = public_url
        if registration_token_param:
            env["REGISTRATION_TOKEN_PARAM"] = registration_token_param

        fn = lambda_.Function(
            self,
            "Api",
            runtime=lambda_.Runtime.PYTHON_3_12,
            architecture=lambda_.Architecture.ARM_64,
            handler="handler.handler",
            code=lambda_.Code.from_asset(SRC, exclude=["**/__pycache__", "*.pyc"]),
            memory_size=256,
            timeout=cdk.Duration.seconds(20),
            environment=env,
            log_group=logs.LogGroup(
                self,
                "ApiLogs",
                retention=logs.RetentionDays.TWO_WEEKS,
                removal_policy=cdk.RemovalPolicy.DESTROY,
            ),
            description=f"Peaje 402 ({stage_name}): cobro por artículo a agentes con CoDi",
        )
        table.grant_read_write_data(fn)
        key.grant_encrypt_decrypt(fn)

        if registration_token_param:
            clean_param = registration_token_param.lstrip("/")
            fn.add_to_role_policy(
                iam.PolicyStatement(
                    actions=["ssm:GetParameter"],
                    resources=[
                        cdk.Stack.of(self).format_arn(
                            service="ssm",
                            resource="parameter",
                            resource_name=clean_param,
                        )
                    ],
                )
            )

        http_api = apigw.HttpApi(self, "HttpApi", api_name=f"peaje402-{stage_name}", create_default_stage=True)
        integration = integrations.HttpLambdaIntegration("ApiIntegration", fn)
        for method, path in ROUTES:
            http_api.add_routes(path=path, methods=[apigw.HttpMethod(method)], integration=integration)

        stage = http_api.default_stage.node.default_child
        stage.add_property_override(
            "DefaultRouteSettings",
            {"ThrottlingRateLimit": 20, "ThrottlingBurstLimit": 40},
        )

        cdk.CfnOutput(self, "ApiUrl", value=http_api.api_endpoint, description="URL del backend para el plugin")
        cdk.CfnOutput(self, "TableName", value=table.table_name)
