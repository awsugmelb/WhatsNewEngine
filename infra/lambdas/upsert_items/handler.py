"""Idempotent upsert of normalised items into the Announcements table.
Conditional write on a content hash, so re-runs are safe. Returns the guids
that are new or changed (i.e. need (re)scoring). (Ingestion pipeline, step 2.)"""
import json
import os
import time
import hashlib

import boto3
from botocore.exceptions import ClientError

s3 = boto3.client("s3")
ddb = boto3.client("dynamodb")

TABLE = os.environ["ANNOUNCEMENTS_TABLE"]
STAGING_BUCKET = os.environ["STAGING_BUCKET"]
TTL_DAYS = int(os.environ.get("TTL_DAYS", "180"))


def _hash(item) -> str:
    return hashlib.sha256(
        (item["title"] + item["descriptionText"]).encode("utf-8")
    ).hexdigest()


def handler(event, context):
    items_key = event["items_key"]
    obj = s3.get_object(Bucket=STAGING_BUCKET, Key=items_key)
    items = json.loads(obj["Body"].read())
    ttl = int(time.time()) + TTL_DAYS * 86400

    pending = []
    for it in items:
        content_hash = _hash(it)
        ddb_item = {
            "PK": {"S": f"ANN#{it['guid']}"}, "SK": {"S": "META"},
            "guid": {"S": it["guid"]}, "title": {"S": it["title"]},
            "link": {"S": it["link"]}, "descriptionText": {"S": it["descriptionText"]},
            "publishedAt": {"S": it["publishedAt"]},
            "primaryCategory": {"S": it["primaryCategory"]},
            "regionApplicabilityUnknown": {"BOOL": it["regionApplicabilityUnknown"]},
            "contentHash": {"S": content_hash}, "ttl": {"N": str(ttl)},
        }
        if it["regionsDetected"]:
            ddb_item["regionsDetected"] = {"SS": it["regionsDetected"]}
        try:
            ddb.put_item(
                TableName=TABLE, Item=ddb_item,
                ConditionExpression="attribute_not_exists(PK) OR contentHash <> :h",
                ExpressionAttributeValues={":h": {"S": content_hash}},
            )
            pending.append(it["guid"])
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise
            # unchanged -> skip
    return {"run_id": event["run_id"], "pending": pending, "pending_count": len(pending)}
