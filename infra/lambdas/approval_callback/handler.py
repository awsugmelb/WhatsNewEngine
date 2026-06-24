"""Lambda Function URL behind the approve/reject links. Resolves the waiting
Step Functions task by its token. Approve and reject both succeed the task with
a decision so the state machine can branch."""
import json

import boto3

sfn = boto3.client("stepfunctions")


def _html(title, body):
    return {
        "statusCode": 200,
        "headers": {"content-type": "text/html"},
        "body": f"<html><body style='font-family:Arial;padding:2rem'>"
                f"<h2>{title}</h2><p>{body}</p></body></html>",
    }


def handler(event, context):
    params = event.get("queryStringParameters") or {}
    token = params.get("token")
    decision = (params.get("decision") or "").lower()
    if not token or decision not in ("approve", "reject"):
        return _html("Invalid request", "Missing or invalid token/decision.")
    try:
        sfn.send_task_success(
            taskToken=token,
            output=json.dumps({"decision": decision}),
        )
    except sfn.exceptions.TaskTimedOut:
        return _html("Too late", "This review already auto-approved and published.")
    except sfn.exceptions.TaskDoesNotExist:
        return _html("Already handled", "This deck was already actioned.")
    verb = "approved — publishing now." if decision == "approve" else "rejected."
    return _html("Thanks!", f"The deck was {verb}")
