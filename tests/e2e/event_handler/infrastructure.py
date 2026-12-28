from __future__ import annotations

import socket
import time

from aws_cdk import CfnOutput, Duration
from aws_cdk import aws_apigateway as apigwv1
from aws_cdk import aws_apigatewayv2_alpha as apigwv2
from aws_cdk import aws_apigatewayv2_authorizers_alpha as apigwv2authorizers
from aws_cdk import aws_apigatewayv2_integrations_alpha as apigwv2integrations
from aws_cdk import aws_elasticloadbalancingv2 as elbv2
from aws_cdk import aws_elasticloadbalancingv2_targets as targets
from aws_cdk.aws_lambda import Function, FunctionUrlAuthType

from tests.e2e.utils.infrastructure import BaseInfrastructure

LISTENER_READY_TIMEOUT_SECONDS = 300
LISTENER_POLL_INTERVAL_SECONDS = 5.0


def wait_for_listener(
    host: str,
    port: int,
    timeout_seconds: float = LISTENER_READY_TIMEOUT_SECONDS,
    interval_seconds: float = LISTENER_POLL_INTERVAL_SECONDS,
) -> None:
    """Block until the load balancer accepts TCP connections on `port`.

    A listener added to an ALB that already exists takes up to a couple of minutes to serve traffic, and until
    then the ALB refuses the connection. When each stack created its own ALB this wait was hidden inside the
    deploy; with the shared foundation ALB the stack is complete seconds after the listener is created.
    """
    deadline = time.monotonic() + timeout_seconds
    while True:
        try:
            with socket.create_connection((host, port), timeout=interval_seconds):
                return
        except OSError as exc:
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"ALB listener {host}:{port} did not accept connections within {timeout_seconds:.0f}s",
                ) from exc
            time.sleep(interval_seconds)


class EventHandlerStack(BaseInfrastructure):
    def deploy(self) -> dict[str, str]:
        outputs = super().deploy()
        for key, value in outputs.items():
            if key.startswith("ALB") and key.endswith("ListenerPort"):
                wait_for_listener(outputs["ALBDnsName"], int(value))
        return outputs

    def create_resources(self):
        functions = self.create_lambda_functions(function_props={"timeout": Duration.seconds(10)})

        self._create_alb(function=[functions["AlbHandler"], functions["AlbHandlerWithBodyNone"]])
        self._create_api_gateway_rest(
            function=[
                functions["ApiGatewayRestHandler"],
                functions["OpenapiHandler"],
                functions["OpenapiHandlerWithPep563"],
                functions["DataValidationAndMiddleware"],
                functions["DataValidationWithFields"],
            ],
        )
        self._create_api_gateway_http(function=functions["ApiGatewayHttpHandler"])
        self._create_lambda_function_url(function=functions["LambdaFunctionUrlHandler"])

    def _create_alb(self, function: list[Function]):
        # The ALB is shared (foundation stack). Each runtime owns a block of ports, so six runtimes can add their
        # listeners at the same time without colliding; the tests read the ports from the stack outputs.
        alb = self.foundation_alb()
        CfnOutput(self.stack, "ALBDnsName", value=self.foundation.alb_dns_name)

        # Function with Body
        self._create_alb_listener(alb=alb, name="Basic", port=self.runtime_port(0), function=function[0])
        self._create_alb_listener(
            alb=alb,
            name="MultiValueHeader",
            port=self.runtime_port(1),
            function=function[0],
            attributes={"lambda.multi_value_headers.enabled": "true"},
        )

        # Function without Body
        self._create_alb_listener(alb=alb, name="BasicWithoutBody", port=self.runtime_port(2), function=function[1])

    def _create_alb_listener(
        self,
        alb: elbv2.IApplicationLoadBalancer,
        name: str,
        port: int,
        function: Function,
        attributes: dict[str, str] | None = None,
    ):
        listener = alb.add_listener(name, port=port, protocol=elbv2.ApplicationProtocol.HTTP)
        target = listener.add_targets(f"ALB{name}Target", targets=[targets.LambdaTarget(function)])
        if attributes is not None:
            for key, value in attributes.items():
                target.set_attribute(key, value)
        CfnOutput(self.stack, f"ALB{name}ListenerPort", value=str(port))

    def _create_api_gateway_http(self, function: Function):
        apigw = apigwv2.HttpApi(
            self.stack,
            "APIGatewayHTTP",
            create_default_stage=True,
            default_authorizer=apigwv2authorizers.HttpIamAuthorizer(),
        )
        apigw.add_routes(
            path="/todos",
            methods=[apigwv2.HttpMethod.POST],
            integration=apigwv2integrations.HttpLambdaIntegration("TodosIntegration", function),
        )

        CfnOutput(self.stack, "APIGatewayHTTPUrl", value=(apigw.url or ""))

    def _create_api_gateway_rest(self, function: list[Function]):
        apigw = apigwv1.RestApi(
            self.stack,
            "APIGatewayRest",
            deploy_options=apigwv1.StageOptions(stage_name="dev"),
            # disables creation of a role that is not destroyed due to a breaking change in CDK
            # https://github.com/aws/aws-cdk/issues/22020
            cloud_watch_role=False,
        )

        todos = apigw.root.add_resource("todos")
        todos.add_method("POST", apigwv1.LambdaIntegration(function[0], proxy=True))

        openapi_schema = apigw.root.add_resource("openapi_schema")
        openapi_schema.add_method("GET", apigwv1.LambdaIntegration(function[1], proxy=True))

        openapi_schema = apigw.root.add_resource("openapi_schema_with_pep563")
        openapi_schema.add_method("GET", apigwv1.LambdaIntegration(function[2], proxy=True))

        openapi_schema = apigw.root.add_resource("data_validation_middleware")
        openapi_schema.add_method("GET", apigwv1.LambdaIntegration(function[3], proxy=True))

        openapi_schema = apigw.root.add_resource("data_validation_with_fields")
        openapi_schema.add_method("POST", apigwv1.LambdaIntegration(function[4], proxy=True))

        CfnOutput(self.stack, "APIGatewayRestUrl", value=apigw.url)

    def _create_lambda_function_url(self, function: Function):
        # Maintenance: move auth to IAM when we create sigv4 builders
        function_url = function.add_function_url(auth_type=FunctionUrlAuthType.AWS_IAM)
        CfnOutput(self.stack, "LambdaFunctionUrl", value=function_url.url)
