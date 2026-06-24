"""Publish a pipeline failure to the failure SNS topic. Target of the Step
Functions catch-all."""
import json
import os
import boto3

sns = boto3.client("sns")
TOPIC = os.environ["FAILURE_TOPIC_ARN"]


def handler(event, context):
    sns.publish(
        TopicArn=TOPIC,
        Subject="What's New Engine pipeline failure",
        Message=json.dumps(event, default=str)[:250000],
    )
    return {"notified": True}
