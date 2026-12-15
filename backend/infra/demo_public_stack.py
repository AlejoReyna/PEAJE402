"""Demo pública de Peaje 402: WordPress real + /demo + backend simulado, detrás de CloudFront (HTTPS).

Una instancia EC2 (Graviton, Amazon Linux 2023) corre deploy/cloud-demo/docker-compose.cloud.yml:
MariaDB, DynamoDB Local, el backend con pey simulado, WordPress con el plugin instalado desde el ZIP,
la aplicación /demo y un proxy nginx con límites por visitante.

Decisiones de seguridad:
- Solo CloudFront llega al puerto 80 (lista de prefijos administrada «origin-facing» de CloudFront).
- Sin SSH: la administración es por AWS Systems Manager Session Manager.
- IMDSv2 obligatorio con un salto, así los contenedores no alcanzan las credenciales de la instancia.
- Disco cifrado. La instancia solo puede leer su paquete de código y un parámetro con su dominio.
- Datos y credenciales 100 % sintéticos, generados en la instancia. Ninguna llave de pey real.

El dominio público lo crea CloudFront después de la instancia; un recurso personalizado lo guarda en
SSM y el arranque de la instancia lo espera. Así no hay dependencia circular.
"""
from __future__ import annotations

from pathlib import Path

import aws_cdk as cdk
from aws_cdk import aws_cloudfront as cloudfront
from aws_cdk import aws_cloudfront_origins as origins
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_iam as iam
from aws_cdk import aws_s3_assets as s3_assets
from aws_cdk import custom_resources as cr
from constructs import Construct

REPO_ROOT = str(Path(__file__).resolve().parents[2])

# Nada de esto viaja a la instancia: secretos locales, dependencias, artefactos y el historial de git.
ASSET_EXCLUDE = [
    ".git",
    ".git/**",
    ".venv",
    ".venv/**",
    ".demo-state",
    ".demo-state/**",
    "**/.env",
    "**/*.env",
    "**/cdk.out",
    "**/cdk.out/**",
    "**/__pycache__",
    "**/*.pyc",
    "**/.pytest_cache",
    "**/node_modules",
    "**/vendor",
    "**/*.egg-info",
    "dist",
    "dist/**",
    "evidence",
    "evidence/**",
    "*.bundle",
    "LEEME_AL_DESPERTAR.md",
]

COMPOSE_VERSION = "v2.29.7"
HOST_PARAM = "/peaje402/demo/public-host"


class DemoPublicStack(cdk.Stack):
    @property
    def availability_zones(self) -> list[str]:
        # Una sola zona fija: la síntesis no necesita consultar la cuenta.
        return [f"{self.region}a"]

    def __init__(
        self,
        scope: Construct,
        cid: str,
        *,
        cloudfront_prefix_list_id: str,
        instance_type: str = "t4g.medium",
        **kwargs,
    ):
        super().__init__(scope, cid, **kwargs)
        if not cloudfront_prefix_list_id.startswith("pl-"):
            raise ValueError("cloudfront_prefix_list_id debe ser el id pl-… de com.amazonaws.global.cloudfront.origin-facing")

        vpc = ec2.Vpc(
            self,
            "Vpc",
            max_azs=1,
            nat_gateways=0,
            subnet_configuration=[
                ec2.SubnetConfiguration(name="publica", subnet_type=ec2.SubnetType.PUBLIC, cidr_mask=24)
            ],
        )

        sg = ec2.SecurityGroup(
            self,
            "OrigenSoloCloudFront",
            vpc=vpc,
            description="Peaje 402 demo: puerto 80 solo desde CloudFront; sin SSH",
            allow_all_outbound=True,
        )
        sg.add_ingress_rule(
            ec2.Peer.prefix_list(cloudfront_prefix_list_id),
            ec2.Port.tcp(80),
            "Solo CloudFront (origin-facing)",
        )

        role = iam.Role(
            self,
            "InstanceRole",
            assumed_by=iam.ServicePrincipal("ec2.amazonaws.com"),
            managed_policies=[iam.ManagedPolicy.from_aws_managed_policy_name("AmazonSSMManagedInstanceCore")],
            description="Peaje 402 demo: Session Manager, leer su código y su dominio público",
        )
        host_param_arn = self.format_arn(service="ssm", resource="parameter", resource_name=HOST_PARAM.lstrip("/"))
        role.add_to_policy(iam.PolicyStatement(actions=["ssm:GetParameter"], resources=[host_param_arn]))

        code = s3_assets.Asset(self, "Codigo", path=REPO_ROOT, exclude=ASSET_EXCLUDE)
        code.grant_read(role)

        user_data = ec2.UserData.for_linux()
        zip_path = user_data.add_s3_download_command(bucket=code.bucket, bucket_key=code.s3_object_key)
        user_data.add_commands(
            "set -euo pipefail",
            "dnf install -y docker unzip zip",
            "systemctl enable --now docker",
            "mkdir -p /usr/local/lib/docker/cli-plugins",
            "cd /usr/local/lib/docker/cli-plugins",
            f"curl -fsSLo docker-compose https://github.com/docker/compose/releases/download/{COMPOSE_VERSION}/docker-compose-linux-aarch64",
            f"curl -fsSLo docker-compose.sha256 https://github.com/docker/compose/releases/download/{COMPOSE_VERSION}/docker-compose-linux-aarch64.sha256",
            "echo \"$(cut -d' ' -f1 docker-compose.sha256)  docker-compose\" | sha256sum -c -",
            "chmod 755 docker-compose && rm -f docker-compose.sha256",
            "mkdir -p /opt/peaje402",
            f"unzip -q -o {zip_path} -d /opt/peaje402",
            "HOST=''",
            "for i in $(seq 1 90); do",
            f"  HOST=$(aws ssm get-parameter --region {self.region} --name {HOST_PARAM} --query Parameter.Value --output text 2>/dev/null || true)",
            "  [ -n \"$HOST\" ] && [ \"$HOST\" != None ] && break",
            "  sleep 10",
            "done",
            "bash /opt/peaje402/deploy/cloud-demo/bootstrap.sh \"$HOST\" > /var/log/peaje402-demo.log 2>&1",
        )

        instance = ec2.Instance(
            self,
            "Demo",
            vpc=vpc,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PUBLIC),
            instance_type=ec2.InstanceType(instance_type),
            machine_image=ec2.MachineImage.latest_amazon_linux2023(cpu_type=ec2.AmazonLinuxCpuType.ARM_64),
            security_group=sg,
            role=role,
            user_data=user_data,
            require_imdsv2=True,
            associate_public_ip_address=True,
            block_devices=[
                ec2.BlockDevice(
                    device_name="/dev/xvda",
                    volume=ec2.BlockDeviceVolume.ebs(
                        20, encrypted=True, volume_type=ec2.EbsDeviceVolumeType.GP3, delete_on_termination=True
                    ),
                )
            ],
        )

        distribution = cloudfront.Distribution(
            self,
            "Cdn",
            comment="Peaje 402 · demo pública (simulación, sin movimiento de dinero)",
            price_class=cloudfront.PriceClass.PRICE_CLASS_100,
            http_version=cloudfront.HttpVersion.HTTP2_AND_3,
            default_behavior=cloudfront.BehaviorOptions(
                origin=origins.HttpOrigin(
                    instance.instance_public_dns_name,
                    protocol_policy=cloudfront.OriginProtocolPolicy.HTTP_ONLY,
                    http_port=80,
                    read_timeout=cdk.Duration.seconds(60),
                ),
                viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                allowed_methods=cloudfront.AllowedMethods.ALLOW_ALL,
                # Nada se guarda en caché: cada respuesta depende de quién pide (persona o agente).
                cache_policy=cloudfront.CachePolicy.CACHING_DISABLED,
                origin_request_policy=cloudfront.OriginRequestPolicy.ALL_VIEWER_AND_CLOUDFRONT_2022,
                response_headers_policy=cloudfront.ResponseHeadersPolicy.SECURITY_HEADERS,
            ),
        )

        put_host = cr.AwsCustomResource(
            self,
            "GuardaDominio",
            on_create=cr.AwsSdkCall(
                service="SSM",
                action="putParameter",
                parameters={"Name": HOST_PARAM, "Value": distribution.distribution_domain_name, "Type": "String", "Overwrite": True},
                physical_resource_id=cr.PhysicalResourceId.of(HOST_PARAM),
            ),
            on_update=cr.AwsSdkCall(
                service="SSM",
                action="putParameter",
                parameters={"Name": HOST_PARAM, "Value": distribution.distribution_domain_name, "Type": "String", "Overwrite": True},
                physical_resource_id=cr.PhysicalResourceId.of(HOST_PARAM),
            ),
            on_delete=cr.AwsSdkCall(
                service="SSM",
                action="deleteParameter",
                parameters={"Name": HOST_PARAM},
            ),
            policy=cr.AwsCustomResourcePolicy.from_statements(
                [iam.PolicyStatement(actions=["ssm:PutParameter", "ssm:DeleteParameter"], resources=[host_param_arn])]
            ),
            install_latest_aws_sdk=False,
        )
        put_host.node.add_dependency(distribution)

        cdk.CfnOutput(self, "DemoUrl", value=f"https://{distribution.distribution_domain_name}/demo",
                      description="Demo pública (tarda unos minutos en arrancar tras el despliegue)")
        cdk.CfnOutput(self, "WordPressUrl", value=f"https://{distribution.distribution_domain_name}/")
        cdk.CfnOutput(self, "InstanceId", value=instance.instance_id,
                      description="Para Session Manager: aws ssm start-session --target <id>")
