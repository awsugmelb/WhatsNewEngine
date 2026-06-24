"""Amazon Bedrock AgentCore resources: a Memory store and a single Runtime
(dispatched by `action` = score | build_deck). The agent container image is
built separately and pushed to the ECR repo created in StorageStack."""
from aws_cdk import (
    Stack,
    aws_iam as iam,
    aws_bedrockagentcore as agentcore,
)
from constructs import Construct

from .config import SCORING_MODEL_ID, DECK_MODEL_ID, BEDROCK_REGION
from .storage_stack import StorageStack


class AgentCoreStack(Stack):
    def __init__(self, scope: Construct, cid: str, storage: StorageStack,
                 image_tag: str = "latest", **kw) -> None:
        super().__init__(scope, cid, **kw)

        # --- Memory: session/working memory for the agent. The durable community
        #     profile and "already presented" history live in DynamoDB (the
        #     multi-tenant source of truth); this is the AgentCore-native store.
        self.memory = agentcore.CfnMemory(
            self, "Memory",
            name="whatsnew_memory",
            event_expiry_duration=90,   # days; min 3, max 365
            description="What's New Engine agent working memory",
        )

        # --- Runtime execution role (assumed by the AgentCore service).
        self.runtime_role = iam.Role(
            self, "RuntimeRole",
            assumed_by=iam.ServicePrincipal("bedrock-agentcore.amazonaws.com"),
            description="Execution role for the What's New AgentCore Runtime",
        )
        # Pull the agent image from ECR + write logs.
        storage.agent_repo.grant_pull(self.runtime_role)
        self.runtime_role.add_to_policy(iam.PolicyStatement(
            actions=["ecr:GetAuthorizationToken"], resources=["*"],
        ))
        self.runtime_role.add_to_policy(iam.PolicyStatement(
            actions=["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
            resources=["*"],
        ))
        # Invoke Claude models for scoring + blurbs.
        self.runtime_role.add_to_policy(iam.PolicyStatement(
            actions=["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"],
            resources=["*"],   # tighten to specific model ARNs once pinned
        ))
        # Read/write its own Memory.
        self.runtime_role.add_to_policy(iam.PolicyStatement(
            actions=[
                "bedrock-agentcore:CreateEvent", "bedrock-agentcore:ListEvents",
                "bedrock-agentcore:RetrieveMemoryRecords", "bedrock-agentcore:GetMemoryRecord",
            ],
            resources=[self.memory.attr_memory_arn],
        ))
        # Write deck drafts to S3.
        storage.deck_bucket.grant_put(self.runtime_role)
        storage.deck_bucket.grant_read(self.runtime_role)

        image_uri = f"{storage.agent_repo.repository_uri}:{image_tag}"

        self.runtime = agentcore.CfnRuntime(
            self, "Runtime",
            agent_runtime_name="whatsnew_agent",
            agent_runtime_artifact=agentcore.CfnRuntime.AgentRuntimeArtifactProperty(
                container_configuration=agentcore.CfnRuntime.ContainerConfigurationProperty(
                    container_uri=image_uri,
                ),
            ),
            network_configuration=agentcore.CfnRuntime.NetworkConfigurationProperty(
                network_mode="PUBLIC",   # outbound internet for region page-fetch
            ),
            protocol_configuration="HTTP",
            role_arn=self.runtime_role.role_arn,
            environment_variables={
                "SCORING_MODEL_ID": SCORING_MODEL_ID,
                "DECK_MODEL_ID": DECK_MODEL_ID,
                "BEDROCK_REGION": BEDROCK_REGION,
                "DECK_BUCKET": storage.deck_bucket.bucket_name,
                "MEMORY_ID": self.memory.attr_memory_id,
            },
            description="What's New Engine scoring + deck-build agent",
        )
        self.runtime.add_dependency(self.memory)

        # The Runtime references the role by ARN (a plain string), so CDK can't
        # infer that the role's permissions must exist first. Without this, the
        # AgentCore service validates the ECR image before the role's policy is
        # attached and fails with "Access denied while validating ECR URI".
        default_policy = self.runtime_role.node.try_find_child("DefaultPolicy")
        if default_policy is not None:
            self.runtime.node.add_dependency(default_policy)

        self.runtime_arn = self.runtime.attr_agent_runtime_arn
