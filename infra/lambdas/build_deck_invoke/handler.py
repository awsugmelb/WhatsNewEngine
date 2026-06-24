"""Invoke the AgentCore Runtime (action=build_deck) to render the .pptx into S3
as a draft. The agent polishes blurbs and builds slides with python-pptx.
(Deck pipeline, step 2.)"""
import json
import os
import uuid

import boto3
from botocore.config import Config

# Deck render can take a while in the agent; raise the client read timeout well
# above the default 60s (see score_invoke for the same fix).
agentcore = boto3.client("bedrock-agentcore", config=Config(
    read_timeout=870, connect_timeout=10, retries={"max_attempts": 0}))

RUNTIME_ARN = os.environ["RUNTIME_ARN"]
DECK_BUCKET = os.environ["DECK_BUCKET"]


def handler(event, context):
    cid = event["communityId"]
    deck_id = event["deckId"]
    draft_key = f"decks/{cid}/{event['meetupDate']}/draft.pptx"
    payload = {
        "action": "build_deck",
        "communityId": cid,
        "communityName": event.get("communityName", cid),
        "deckId": deck_id,
        "manifest": event["manifest"],
        "s3_bucket": DECK_BUCKET,
        "s3_key": draft_key,
    }
    session_id = f"{cid}-deck-{uuid.uuid4().hex}{uuid.uuid4().hex}"[:64]
    resp = agentcore.invoke_agent_runtime(
        agentRuntimeArn=RUNTIME_ARN,
        runtimeSessionId=session_id,
        qualifier="DEFAULT",
        payload=json.dumps(payload).encode("utf-8"),
    )
    result = json.loads(resp["response"].read())
    return {**event, "draftKey": draft_key, "slides": result.get("slides", 0)}
