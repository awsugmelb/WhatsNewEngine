"""Storage + messaging spine: DynamoDB tables, the deck bucket, the event bus,
and SNS topics. Every other stack consumes these constructs."""
from aws_cdk import (
    Stack, RemovalPolicy,
    aws_dynamodb as ddb,
    aws_s3 as s3,
    aws_events as events,
    aws_sns as sns,
    aws_ecr as ecr,
    custom_resources as cr,
)
from constructs import Construct

from .config import COMMUNITIES


class StorageStack(Stack):
    def __init__(self, scope: Construct, cid: str, **kw) -> None:
        super().__init__(scope, cid, **kw)

        STR = ddb.AttributeType.STRING
        NUM = ddb.AttributeType.NUMBER
        billing = ddb.BillingMode.PAY_PER_REQUEST

        # --- Announcements: canonical, community-agnostic (DESIGN.md Section 3)
        self.announcements = ddb.Table(
            self, "Announcements",
            partition_key=ddb.Attribute(name="PK", type=STR),   # ANN#<guid>
            sort_key=ddb.Attribute(name="SK", type=STR),          # META
            billing_mode=billing,
            time_to_live_attribute="ttl",
            removal_policy=RemovalPolicy.RETAIN,
            point_in_time_recovery_specification=ddb.PointInTimeRecoverySpecification(
                point_in_time_recovery_enabled=True),
        )

        # --- Scores: one row per (community, announcement); relevance is data,
        #     never a flag. Two GSIs drive the time-window and per-category reads.
        self.scores = ddb.Table(
            self, "Scores",
            partition_key=ddb.Attribute(name="PK", type=STR),     # COMMUNITY#<cid>
            sort_key=ddb.Attribute(name="SK", type=STR),          # ANN#<guid>
            billing_mode=billing,
            removal_policy=RemovalPolicy.RETAIN,
            point_in_time_recovery_specification=ddb.PointInTimeRecoverySpecification(
                point_in_time_recovery_enabled=True),
        )
        # "most relevant in last 24h / since last meetup"
        self.scores.add_global_secondary_index(
            index_name="byTime",
            partition_key=ddb.Attribute(name="communityKey", type=STR),   # COMMUNITY#<cid>
            sort_key=ddb.Attribute(name="publishedAt", type=STR),          # ISO-8601
        )
        # "top k per category" for the deck
        self.scores.add_global_secondary_index(
            index_name="byCategoryScore",
            partition_key=ddb.Attribute(name="communityCategoryKey", type=STR),  # COMMUNITY#<cid>#<Category>
            sort_key=ddb.Attribute(name="relevanceScore", type=NUM),
        )

        # --- Presentations: per-community history (replaces the "selected" flag)
        self.presentations = ddb.Table(
            self, "Presentations",
            partition_key=ddb.Attribute(name="PK", type=STR),     # COMMUNITY#<cid>
            sort_key=ddb.Attribute(name="SK", type=STR),          # PRESENTED#<guid>
            billing_mode=billing,
            removal_policy=RemovalPolicy.RETAIN,
        )

        # --- Communities: per-tenant config
        self.communities = ddb.Table(
            self, "Communities",
            partition_key=ddb.Attribute(name="PK", type=STR),     # COMMUNITY#<cid>
            billing_mode=billing,
            removal_policy=RemovalPolicy.RETAIN,
        )

        # --- Runs: one row per state-machine execution (observability)
        self.runs = ddb.Table(
            self, "Runs",
            partition_key=ddb.Attribute(name="PK", type=STR),     # RUN#<pipeline>
            sort_key=ddb.Attribute(name="SK", type=STR),          # <runId>
            billing_mode=billing,
            time_to_live_attribute="ttl",
            removal_policy=RemovalPolicy.RETAIN,
        )

        # --- Deck bucket, with EventBridge notifications enabled so the future
        #     distribution pipeline can also trigger off Object Created.
        self.deck_bucket = s3.Bucket(
            self, "DeckBucket",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            encryption=s3.BucketEncryption.S3_MANAGED,
            enforce_ssl=True,
            event_bridge_enabled=True,
            versioned=True,
            removal_policy=RemovalPolicy.RETAIN,
        )

        # --- ECR repo for the AgentCore agent image. Lives here so it can be
        #     deployed and pushed to BEFORE the AgentCore Runtime references it.
        self.agent_repo = ecr.Repository(
            self, "AgentRepo",
            image_scan_on_push=True,
            removal_policy=RemovalPolicy.RETAIN,
        )

        # --- Custom event bus for the DeckPublished contract (DESIGN.md Section 8)
        self.bus = events.EventBus(self, "Bus", event_bus_name="whatsnew-events")

        # --- Notifications
        self.review_topic = sns.Topic(self, "ReviewTopic", display_name="What's New deck review")
        self.failure_topic = sns.Topic(self, "FailureTopic", display_name="What's New pipeline failures")

        # --- Seed the Communities table from config at deploy time.
        for c in COMMUNITIES:
            cr.AwsCustomResource(
                self, f"Seed{c.community_id.title()}",
                on_create=cr.AwsSdkCall(
                    service="DynamoDB", action="putItem",
                    parameters={
                        "TableName": self.communities.table_name,
                        "Item": {
                            "PK": {"S": f"COMMUNITY#{c.community_id}"},
                            "communityId": {"S": c.community_id},
                            "name": {"S": c.name},
                            "regionsOfInterest": {"SS": c.regions_of_interest},
                            "governanceMode": {"S": c.governance_mode},
                            "reviewTimeoutHours": {"N": str(c.review_timeout_hours)},
                            "active": {"BOOL": c.active},
                        },
                    },
                    physical_resource_id=cr.PhysicalResourceId.of(f"seed-{c.community_id}"),
                ),
                on_update=cr.AwsSdkCall(
                    service="DynamoDB", action="putItem",
                    parameters={
                        "TableName": self.communities.table_name,
                        "Item": {
                            "PK": {"S": f"COMMUNITY#{c.community_id}"},
                            "communityId": {"S": c.community_id},
                            "name": {"S": c.name},
                            "regionsOfInterest": {"SS": c.regions_of_interest},
                            "governanceMode": {"S": c.governance_mode},
                            "reviewTimeoutHours": {"N": str(c.review_timeout_hours)},
                            "active": {"BOOL": c.active},
                        },
                    },
                    physical_resource_id=cr.PhysicalResourceId.of(f"seed-{c.community_id}"),
                ),
                policy=cr.AwsCustomResourcePolicy.from_sdk_calls(
                    resources=[self.communities.table_arn]
                ),
            )
