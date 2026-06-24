"""Community-agnostic salience pre-filter (DESIGN.md Section 4). Cheap,
deterministic heuristic: how big a deal is this announcement, independent of any
community? Only items above the floor get the expensive per-community LLM
scoring. Caps multi-tenant cost growth. (Ingestion pipeline, step 3.)"""
import os
import boto3

ddb = boto3.client("dynamodb")

TABLE = os.environ["ANNOUNCEMENTS_TABLE"]
FLOOR = int(os.environ.get("SALIENCE_FLOOR", "50"))

# keyword -> points; tuned to favour launches/GA/region expansion and
# de-prioritise minor/marketplace items.
SIGNALS = [
    (40, ["generally available", "general availability", "now available", "announcing", "launch", "introduc"]),
    (25, ["new region", "additional regions", "expands to", "asia pacific"]),
    (15, ["preview", "support for", "new capability", "new feature"]),
    (-30, ["aws marketplace", "competency", "partner", "now in the aws", "price reduction"]),
]


def _salience(title: str, desc: str) -> int:
    text = f"{title} {desc}".lower()
    score = 30  # baseline
    for pts, kws in SIGNALS:
        if any(k in text for k in kws):
            score += pts
    return max(0, min(100, score))


def handler(event, context):
    above_floor = []
    for guid in event.get("pending", []):
        resp = ddb.get_item(
            TableName=TABLE,
            Key={"PK": {"S": f"ANN#{guid}"}, "SK": {"S": "META"}},
            ProjectionExpression="title, descriptionText",
        )
        item = resp.get("Item")
        if not item:
            continue
        sal = _salience(item["title"]["S"], item["descriptionText"]["S"])
        ddb.update_item(
            TableName=TABLE,
            Key={"PK": {"S": f"ANN#{guid}"}, "SK": {"S": "META"}},
            UpdateExpression="SET salienceScore = :s",
            ExpressionAttributeValues={":s": {"N": str(sal)}},
        )
        if sal >= FLOOR:
            above_floor.append(guid)
    return {"run_id": event["run_id"], "above_floor": above_floor,
            "above_floor_count": len(above_floor)}
