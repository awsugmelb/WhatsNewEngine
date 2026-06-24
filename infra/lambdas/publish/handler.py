"""Finalise the deck: copy draft -> final, record what each community was shown
(Presentations table — the multi-tenant replacement for a 'selected' flag), emit
the DeckPublished event, and write a run record. (Deck pipeline, final step.)"""
import json
import os
import time

import boto3

s3 = boto3.client("s3")
ddb = boto3.client("dynamodb")
events = boto3.client("events")

DECK_BUCKET = os.environ["DECK_BUCKET"]
PRESENTATIONS_TABLE = os.environ["PRESENTATIONS_TABLE"]
RUNS_TABLE = os.environ["RUNS_TABLE"]
EVENT_BUS = os.environ["EVENT_BUS_NAME"]


def handler(event, context):
    cid = event["communityId"]
    meetup = event["meetupDate"]
    deck_id = event["deckId"]
    draft_key = event["draftKey"]
    final_key = f"decks/{cid}/{meetup}/aws-whats-new.pptx"

    s3.copy_object(Bucket=DECK_BUCKET, Key=final_key,
                   CopySource={"Bucket": DECK_BUCKET, "Key": draft_key})

    now = int(time.time())
    by_category = {}
    for cat in event.get("manifest", []):
        by_category[cat["category"]] = len(cat["items"])
        for it in cat["items"]:
            ddb.put_item(TableName=PRESENTATIONS_TABLE, Item={
                "PK": {"S": f"COMMUNITY#{cid}"},
                "SK": {"S": f"PRESENTED#{it['guid']}"},
                "deckId": {"S": deck_id}, "meetupDate": {"S": meetup},
                "presentedAt": {"N": str(now)},
            })

    decision = event.get("review", {}).get("decision") or event.get("decision", "auto-approved")
    detail = {
        "community": cid, "deckId": deck_id, "meetupDate": meetup,
        "s3Bucket": DECK_BUCKET, "s3Key": final_key,
        "itemCount": event.get("itemCount", 0), "byCategory": by_category,
        "approval": decision,
    }
    events.put_events(Entries=[{
        "Source": "whatsnew.deck", "DetailType": "DeckPublished",
        "Detail": json.dumps(detail), "EventBusName": EVENT_BUS,
    }])

    ddb.put_item(TableName=RUNS_TABLE, Item={
        "PK": {"S": "RUN#deck"}, "SK": {"S": deck_id},
        "status": {"S": "published"}, "approval": {"S": decision},
        "itemCount": {"N": str(event.get("itemCount", 0))},
        "s3Key": {"S": final_key}, "completedAt": {"N": str(now)},
        "ttl": {"N": str(now + 365 * 86400)},
    })
    return {"published": True, "s3Key": final_key, "detail": detail}
