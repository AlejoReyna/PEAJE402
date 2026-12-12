import aws_cdk as cdk
from aws_cdk import aws_lightsail as lightsail
from constructs import Construct


class DemoWordPressStack(cdk.Stack):
    """WordPress de demo en Lightsail (imagen de Bitnami). El plugin se sube a mano desde wp-admin."""

    def __init__(self, scope: Construct, cid: str, **kwargs):
        super().__init__(scope, cid, **kwargs)
        instance = lightsail.CfnInstance(
            self, "WordPress", instance_name="peaje402-demo-wp", blueprint_id="wordpress",
            bundle_id="small_3_0", availability_zone="us-east-2a",
            networking=lightsail.CfnInstance.NetworkingProperty(ports=[
                lightsail.CfnInstance.PortProperty(from_port=80, to_port=80, protocol="tcp"),
                lightsail.CfnInstance.PortProperty(from_port=443, to_port=443, protocol="tcp"),
                lightsail.CfnInstance.PortProperty(from_port=22, to_port=22, protocol="tcp")]),
            tags=[cdk.CfnTag(key="project", value="peaje402")])
        ip = lightsail.CfnStaticIp(self, "StaticIp", static_ip_name="peaje402-demo-wp-ip",
                                   attached_to=instance.instance_name)
        ip.node.add_dependency(instance)
        cdk.CfnOutput(self, "WordPressIp", value=ip.attr_ip_address,
                      description="Apunta tu dominio aquí y corre bncert-tool para HTTPS")
