"""Deck-build pipeline (monthly): select scored items -> render via AgentCore ->
governance gate (auto-publish OR human review with 24h auto-approve) -> publish
to S3 + emit DeckPublished."""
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

from .config import DECK_TOP_K_PER_CATEGORY, DECK_MIN_SCORE
from .storage_stack import StorageStack
from .agentcore_stack import AgentCoreStack


class DeckStack(Stack):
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

        # --- Approval callback (Lambda Function URL behind the approve/reject links)
        approval = fn("ApprovalCallback", "approval_callback")
        approval.add_to_role_policy(iam.PolicyStatement(
            actions=["states:SendTaskSuccess", "states:SendTaskFailure"],
            resources=["*"],   # task tokens are not resource-scopable
        ))
        approval_url = approval.add_function_url(auth_type=_lambda.FunctionUrlAuthType.NONE)

        select = fn("SelectByCategory", "select_by_category", {
            "SCORES_TABLE": storage.scores.table_name,
            "PRESENTATIONS_TABLE": storage.presentations.table_name,
            "COMMUNITIES_TABLE": storage.communities.table_name,
            "TOP_K_PER_CATEGORY": str(DECK_TOP_K_PER_CATEGORY),
            "MIN_SCORE": str(DECK_MIN_SCORE),
        }, timeout=120)
        storage.scores.grant_read_data(select)
        storage.presentations.grant_read_data(select)
        storage.communities.grant_read_data(select)

        build = fn("BuildDeckInvoke", "build_deck_invoke", {
            "RUNTIME_ARN": agentcore.runtime_arn,
            "DECK_BUCKET": storage.deck_bucket.bucket_name,
        }, timeout=900, memory=512)
        build.add_to_role_policy(iam.PolicyStatement(
            actions=["bedrock-agentcore:InvokeAgentRuntime"],
            resources=[agentcore.runtime_arn, f"{agentcore.runtime_arn}/*"],
        ))

        review = fn("RequestReview", "request_review", {
            "REVIEW_TOPIC_ARN": storage.review_topic.topic_arn,
            "APPROVAL_BASE_URL": approval_url.url,
            "DECK_BUCKET": storage.deck_bucket.bucket_name,
        })
        storage.review_topic.grant_publish(review)
        storage.deck_bucket.grant_read(review)

        publish = fn("Publish", "publish", {
            "DECK_BUCKET": storage.deck_bucket.bucket_name,
            "PRESENTATIONS_TABLE": storage.presentations.table_name,
            "RUNS_TABLE": storage.runs.table_name,
            "EVENT_BUS_NAME": storage.bus.event_bus_name,
        }, timeout=120)
        storage.deck_bucket.grant_read_write(publish)
        storage.presentations.grant_write_data(publish)
        storage.runs.grant_write_data(publish)
        storage.bus.grant_put_events_to(publish)

        notify = fn("NotifyFailure", "notify_failure",
                    {"FAILURE_TOPIC_ARN": storage.failure_topic.topic_arn})
        storage.failure_topic.grant_publish(notify)

        # --- Step Functions definition -------------------------------------
        notify_chain = tasks.LambdaInvoke(
            self, "NotifyDeckFailure", lambda_function=notify, payload_response_only=True,
        ).next(sfn.Fail(self, "DeckFailed"))

        t_select = tasks.LambdaInvoke(self, "SelectTask", lambda_function=select,
                                      payload_response_only=True)
        t_build = tasks.LambdaInvoke(self, "BuildDeckTask", lambda_function=build,
                                     payload_response_only=True)
        t_publish = tasks.LambdaInvoke(self, "PublishTask", lambda_function=publish,
                                       payload_response_only=True)

        # Human-review task: pends on its task token; the 24h timeout drives
        # auto-approve. (DESIGN.md Section 9.)
        t_review = tasks.LambdaInvoke(
            self, "RequestReviewTask", lambda_function=review,
            integration_pattern=sfn.IntegrationPattern.WAIT_FOR_TASK_TOKEN,
            task_timeout=sfn.Timeout.duration(Duration.hours(24)),
            payload=sfn.TaskInput.from_object({
                "taskToken": sfn.JsonPath.task_token,
                "draftKey": sfn.JsonPath.string_at("$.draftKey"),
                "communityId": sfn.JsonPath.string_at("$.communityId"),
                "communityName": sfn.JsonPath.string_at("$.communityName"),
                "meetupDate": sfn.JsonPath.string_at("$.meetupDate"),
                "deckId": sfn.JsonPath.string_at("$.deckId"),
                "itemCount": sfn.JsonPath.number_at("$.itemCount"),
            }),
            result_path="$.review",
        )

        auto_approve = sfn.Pass(self, "AutoApprove",
                                result=sfn.Result.from_object({"decision": "auto-approved"}),
                                result_path="$.review")
        rejected = sfn.Succeed(self, "Rejected")
        nothing = sfn.Succeed(self, "NothingToPublish")
        done = sfn.Succeed(self, "DeckDone")

        # timeout -> auto-approve -> publish
        t_review.add_catch(auto_approve, errors=["States.Timeout"], result_path="$.error")
        auto_approve.next(t_publish)

        # decision branch after a human responds
        decided = sfn.Choice(self, "Decision") \
            .when(sfn.Condition.string_equals("$.review.decision", "reject"), rejected) \
            .otherwise(t_publish)
        t_review.next(decided)

        # governance gate
        gate = sfn.Choice(self, "GovernanceGate") \
            .when(sfn.Condition.string_equals("$.governanceMode", "auto_publish"), t_publish) \
            .otherwise(t_review)
        t_build.next(gate)

        # proceed guard (last-Wednesday / has-items)
        proceed = sfn.Choice(self, "ShouldProceed") \
            .when(sfn.Condition.boolean_equals("$.proceed", True), t_build) \
            .otherwise(nothing)

        t_publish.next(done)
        for t in (t_select, t_build, t_review, t_publish):
            t.add_catch(notify_chain, errors=["States.ALL"])

        definition = t_select.next(proceed)

        self.state_machine = sfn.StateMachine(
            self, "DeckStateMachine",
            definition_body=sfn.DefinitionBody.from_chainable(definition),
            timeout=Duration.hours(30),   # > review window
        )

        # --- Schedule: daily 22:00 UTC; the SelectByCategory guard proceeds only
        #     on the last Wednesday of the month (timezone note in README).
        events.Rule(
            self, "DeckSchedule",
            schedule=events.Schedule.cron(minute="0", hour="22"),
            targets=[targets.SfnStateMachine(self.state_machine)],
        )
