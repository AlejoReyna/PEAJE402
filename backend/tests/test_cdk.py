"""Pruebas de las dos pilas CDK (piloto productivo y demo pública). Solo sintetizan: nada se despliega."""
import json
import sys
from pathlib import Path

import aws_cdk as cdk
from aws_cdk.assertions import Match, Template

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from infra.backend_stack import ROUTES, BackendStack  # noqa: E402
from infra.demo_public_stack import ASSET_EXCLUDE, HOST_PARAM, DemoPublicStack  # noqa: E402

ENV = cdk.Environment(account="111111111111", region="us-east-2")


def _pilot():
    app = cdk.App()
    stack = BackendStack(app, "Piloto", env=ENV, registration_token_param="/peaje402/piloto/registro",
                         stage_name="piloto")
    return Template.from_stack(stack)


def _demo():
    app = cdk.App()
    stack = DemoPublicStack(app, "Demo", env=ENV, cloudfront_prefix_list_id="pl-00000000")
    return Template.from_stack(stack)


def test_pilot_has_no_simulation_routes_flags_or_plain_secrets():
    t = _pilot()
    raw = json.dumps(t.to_json())
    for banned in ("_sim", "/dev/", "PEY_MODE", "DEMO_CENT_MODE", "ALLOW_OPEN_REGISTRATION", "ALLOW_PLAIN_CRYPTO",
                   "sk_live", "whsec_"):
        assert banned not in raw, banned
    routes = [r["Properties"]["RouteKey"] for r in t.find_resources("AWS::ApiGatewayV2::Route").values()]
    assert len(routes) == len(ROUTES)
    assert not any("_sim" in r or "/dev" in r for r in routes)


def test_pilot_kms_rotation_retained_table_and_throttling():
    t = _pilot()
    t.has_resource_properties("AWS::KMS::Key", {"EnableKeyRotation": True})
    t.has_resource("AWS::DynamoDB::GlobalTable", {"DeletionPolicy": "Retain", "UpdateReplacePolicy": "Retain"})
    t.has_resource_properties("AWS::ApiGatewayV2::Stage", {
        "DefaultRouteSettings": {"ThrottlingRateLimit": 20, "ThrottlingBurstLimit": 40}})
    t.has_resource_properties("AWS::Lambda::Function", {
        "Runtime": "python3.12", "Architectures": ["arm64"],
        "Environment": {"Variables": Match.object_like({"REGISTRATION_TOKEN_PARAM": "/peaje402/piloto/registro"})}})


def test_pilot_ssm_permission_is_scoped_to_the_one_parameter():
    t = _pilot()
    policies = t.find_resources("AWS::IAM::Policy")
    ssm = [s for p in policies.values() for s in p["Properties"]["PolicyDocument"]["Statement"]
           if "ssm:GetParameter" in json.dumps(s["Action"])]
    assert ssm, "falta el permiso para leer el token de registro"
    for statement in ssm:
        assert "*" not in json.dumps(statement["Resource"]).replace("arn:", "")
        assert "peaje402/piloto/registro" in json.dumps(statement["Resource"])


def test_demo_cloudfront_forces_https_and_never_caches():
    t = _demo()
    t.has_resource_properties("AWS::CloudFront::Distribution", {
        "DistributionConfig": Match.object_like({
            "DefaultCacheBehavior": Match.object_like({
                "ViewerProtocolPolicy": "redirect-to-https",
                # CachingDisabled administrada por AWS
                "CachePolicyId": "4135ea2d-6df8-44a3-9df3-4b5a84be39ad",
            }),
        })})


def test_demo_origin_only_reachable_from_cloudfront_and_has_no_ssh():
    t = _demo()
    groups = t.find_resources("AWS::EC2::SecurityGroup")
    ingress = [r for g in groups.values() for r in g["Properties"].get("SecurityGroupIngress", [])]
    ingress += [r["Properties"] for r in t.find_resources("AWS::EC2::SecurityGroupIngress").values()]
    assert len(ingress) == 1, ingress
    rule = ingress[0]
    assert rule["SourcePrefixListId"] == "pl-00000000"
    assert rule["FromPort"] == 80 and rule["ToPort"] == 80
    raw = json.dumps(t.to_json())
    assert '"FromPort": 22' not in raw
    assert "0.0.0.0/0" not in json.dumps(ingress)


def test_demo_instance_requires_imdsv2_and_encrypted_disk():
    t = _demo()
    t.has_resource_properties("AWS::EC2::LaunchTemplate", {
        "LaunchTemplateData": Match.object_like({"MetadataOptions": Match.object_like({"HttpTokens": "required"})})})
    t.has_resource_properties("AWS::EC2::Instance", {
        "BlockDeviceMappings": [Match.object_like({"Ebs": Match.object_like({"Encrypted": True})})]})


def test_demo_role_reads_only_its_host_parameter_and_has_no_admin():
    t = _demo()
    raw = json.dumps(t.find_resources("AWS::IAM::Policy"))
    assert "AdministratorAccess" not in json.dumps(t.to_json())
    assert '"Action": "*"' not in raw
    assert HOST_PARAM.lstrip("/") in raw


def test_demo_asset_excludes_local_secrets_and_relay_files():
    for pattern in (".git", ".demo-state", "**/.env", "**/vendor", "LEEME_AL_DESPERTAR.md", "*.bundle"):
        assert pattern in ASSET_EXCLUDE


def test_demo_rejects_a_missing_prefix_list():
    app = cdk.App()
    try:
        DemoPublicStack(app, "Mal", env=ENV, cloudfront_prefix_list_id="")
    except ValueError:
        return
    raise AssertionError("debería exigir la lista de prefijos de CloudFront")


def test_cloud_demo_proxy_blocks_simulation_routes():
    conf = (Path(__file__).resolve().parents[2] / "deploy" / "cloud-demo" / "nginx.conf").read_text()
    assert "location ^~ /api/_sim/ { return 404; }" in conf
    assert "location ^~ /_sim/" in conf
    assert "limit_req" in conf
