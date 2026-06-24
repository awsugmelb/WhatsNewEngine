"""Invoke the AgentCore Runtime to score a batch of announcements for ONE
community, then persist per-(community, announcement) rows to the Scores table.
This is the only LLM step in ingestion. (Ingestion pipeline, step 5 — runs once
per active community via the Step Functions Map.)"""
import json
import os
import time
import uuid

import boto3
from botocore.config import Config

ddb = boto3.client("dynamodb")
s3 = boto3.client("s3")
# The agent runs multiple LLM batches synchronously; the default 60s read
# timeout fires long before it returns. Allow up to ~the Lambda timeout.
agentcore = boto3.client("bedrock-agentcore", config=Config(
    read_timeout=870, connect_timeout=10, retries={"max_attempts": 0}))

SCORES_TABLE = os.environ["SCORES_TABLE"]
ANNOUNCEMENTS_TABLE = os.environ["ANNOUNCEMENTS_TABLE"]
RUNTIME_ARN = os.environ["RUNTIME_ARN"]
PROMPT_VERSION = os.environ.get("PROMPT_VERSION", "v1")
MODEL_TIER = os.environ.get("MODEL_TIER", "T4")


def _load(guid):
    r = ddb.get_item(TableName=ANNOUNCEMENTS_TABLE,
                     Key={"PK": {"S": f"ANN#{guid}"}, "SK": {"S": "META"}})
    it = r.get("Item")
    if not it:
        return None
    return {
        "guid": guid,
        "title": it["title"]["S"],
        "descriptionText": it["descriptionText"]["S"],
        "link": it["link"]["S"],
        "publishedAt": it["publishedAt"]["S"],
        "primaryCategory": it["primaryCategory"]["S"],
        "regionApplicabilityUnknown": it.get("regionApplicabilityUnknown", {}).get("BOOL", False),
    }


def handler(event, context):
    community = event["community"]
    cid = community["communityId"]
    guids = event.get("guids", [])
    items = [x for x in (_load(g) for g in guids) if x]
    if not items:
        return {"community": cid, "scored": 0}

    payload = {
        "action": "score",
        "community": community,
        "items": items,
        "promptVersion": PROMPT_VERSION,
    }
    session_id = f"{cid}-{uuid.uuid4().hex}{uuid.uuid4().hex}"[:64]
    resp = agentcore.invoke_agent_runtime(
        agentRuntimeArn=RUNTIME_ARN,
        runtimeSessionId=session_id,
        qualifier="DEFAULT",
        payload=json.dumps(payload).encode("utf-8"),
    )
    body = resp["response"].read()
    scores = json.loads(body).get("scores", [])

    by_guid = {it["guid"]: it for it in items}
    now = int(time.time())
    written = 0
    for sc in scores:
        guid = sc.get("guid")
        src = by_guid.get(guid)
        if not src:
            continue
        flags = sc.get("regionFlags", {}) or {}
        item = {
            "PK": {"S": f"COMMUNITY#{cid}"}, "SK": {"S": f"ANN#{guid}"},
            "communityKey": {"S": f"COMMUNITY#{cid}"},
            "communityCategoryKey": {"S": f"COMMUNITY#{cid}#{src['primaryCategory']}"},
            "relevanceScore": {"N": str(int(sc.get("relevanceScore", 0)))},
            "confidence": {"N": str(int(sc.get("confidence", 0)))},
            "primaryCategory": {"S": src["primaryCategory"]},
            "publishedAt": {"S": src["publishedAt"]},
            "rationale": {"S": (sc.get("rationale", "") or "")[:600]},
            "suggestedBlurb": {"S": (sc.get("suggestedBlurb", "") or "")[:600]},
            "regionFlags": {"M": {k: {"BOOL": bool(v)} for k, v in flags.items()}},
            "modelTier": {"S": MODEL_TIER}, "promptVersion": {"S": PROMPT_VERSION},
            "scoredAt": {"N": str(now)},
        }
        ddb.put_item(TableName=SCORES_TABLE, Item=item)
        written += 1
    return {"community": cid, "scored": written}
