"""Ingestion pipeline: every 6h, fetch -> parse -> upsert -> salience ->
score per active community. Step Functions owns the flow; the only LLM step is
ScoreInvoke (calls the AgentCore Runtime)."""
from aws_cdk import (
    Stack, Duration,
    aws_lambda as _lambda,
    aws_stepfunctions as sfn,
    aws_stepfunctions_tasks as tasks,
    aws_events as events,
    aws_events_targets as targets,
    aws_iam as iam,
)
from constructs import Construct

from .config import RSS_FEED_URL, SALIENCE_FLOOR, ANNOUNCEMENT_TTL_DAYS, SCORING_MODEL_ID
from .storage_stack import StorageStack
from .agentcore_stack import AgentCoreStack


class IngestionStack(Stack):
    def __init__(self, scope: Construct, cid: str, storage: StorageStack,
                 agentcore: AgentCoreStack, **kw) -> None:
        super().__init__(scope, cid, **kw)

        def fn(name, path, env=None, timeout=60, memory=256):
            return _lambda.Function(
                self, name,
                runtime=_lambda.Runtime.PYTHON_3_12,
                handler="handler.handler",
                code=_lambda.Code.from_asset(f"lambdas/{path}"),
                timeout=Duration.seconds(timeout),
                memory_size=memory,
                environment=env or {},
            )

        ingest = fn("IngestFeed", "ingest_feed",
                    {"FEED_URL": RSS_FEED_URL, "STAGING_BUCKET": storage.deck_bucket.bucket_name},
                    timeout=60)
        storage.deck_bucket.grant_put(ingest)

        upsert = fn("UpsertItems", "upsert_items",
                    {"ANNOUNCEMENTS_TABLE": storage.announcements.table_name,
                     "STAGING_BUCKET": storage.deck_bucket.bucket_name,
                     "TTL_DAYS": str(ANNOUNCEMENT_TTL_DAYS)},
                    timeout=120)
        storage.announcements.grant_read_write_data(upsert)
        storage.deck_bucket.grant_read(upsert)

        salience = fn("Salience", "salience",
                      {"ANNOUNCEMENTS_TABLE": storage.announcements.table_name,
                       "SALIENCE_FLOOR": str(SALIENCE_FLOOR)},
                      timeout=120)
        storage.announcements.grant_read_write_data(salience)

        listc = fn("ListCommunities", "list_communities",
                   {"COMMUNITIES_TABLE": storage.communities.table_name})
        storage.communities.grant_read_data(listc)

        score = fn("ScoreInvoke", "score_invoke",
                   {"SCORES_TABLE": storage.scores.table_name,
                    "ANNOUNCEMENTS_TABLE": storage.announcements.table_name,
                    "RUNTIME_ARN": agentcore.runtime_arn,
                    "MODEL_TIER": "T4"},
                   timeout=900, memory=512)
        storage.announcements.grant_read_data(score)
        storage.scores.grant_write_data(score)
        score.add_to_role_policy(iam.PolicyStatement(
            actions=["bedrock-agentcore:InvokeAgentRuntime"],
            resources=[agentcore.runtime_arn, f"{agentcore.runtime_arn}/*"],
        ))

        notify = fn("NotifyFailure", "notify_failure",
                    {"FAILURE_TOPIC_ARN": storage.failure_topic.topic_arn})
        storage.failure_topic.grant_publish(notify)

        # --- Step Functions definition -------------------------------------
        def task(name, lambda_fn):
            return tasks.LambdaInvoke(self, name, lambda_function=lambda_fn,
                                      payload_response_only=True)

        notify_chain = task("NotifyIngestFailure", notify).next(
            sfn.Fail(self, "IngestFailed"))

        t_ingest = task("IngestFeedTask", ingest)
        t_upsert = task("UpsertItemsTask", upsert)
        t_salience = task("SalienceTask", salience)
        t_list = task("ListCommunitiesTask", listc)

        score_task = task("ScoreCommunityTask", score)
        score_map = sfn.Map(
            self, "ScoreCommunities",
            items_path="$.communities",
            item_selector={
                "community": sfn.JsonPath.object_at("$$.Map.Item.Value"),
                "guids": sfn.JsonPath.list_at("$.above_floor"),
            },
            max_concurrency=5,
            result_path=sfn.JsonPath.DISCARD,
        )
        score_map.item_processor(score_task)

        for t in (t_ingest, t_upsert, t_salience, t_list, score_map):
            t.add_catch(notify_chain, errors=["States.ALL"])

        definition = t_ingest.next(t_upsert).next(t_salience).next(t_list).next(
            score_map).next(sfn.Succeed(self, "IngestDone"))

        self.state_machine = sfn.StateMachine(
            self, "IngestStateMachine",
            definition_body=sfn.DefinitionBody.from_chainable(definition),
            timeout=Duration.hours(1),
        )

        # --- Schedule: every 6 hours --------------------------------------
        events.Rule(
            self, "IngestSchedule",
            schedule=events.Schedule.rate(Duration.hours(6)),
            targets=[targets.SfnStateMachine(self.state_machine)],
        )
