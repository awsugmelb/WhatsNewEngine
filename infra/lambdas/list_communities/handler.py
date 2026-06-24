"""Return the active communities to score against. (Ingestion pipeline, step 4 —
feeds the per-community scoring Map.)"""
import os
import boto3

ddb = boto3.client("dynamodb")
TABLE = os.environ["COMMUNITIES_TABLE"]


def handler(event, context):
    resp = ddb.scan(
        TableName=TABLE,
        FilterExpression="active = :t",
        ExpressionAttributeValues={":t": {"BOOL": True}},
    )
    communities = []
    for it in resp.get("Items", []):
        communities.append({
            "communityId": it["communityId"]["S"],
            "name": it.get("name", {}).get("S", ""),
            "regionsOfInterest": [r for r in it.get("regionsOfInterest", {}).get("SS", [])],
        })
    return {
        "run_id": event["run_id"],
        "above_floor": event.get("above_floor", []),
        "communities": communities,
    }
