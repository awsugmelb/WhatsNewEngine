"""Send an organiser a review request with approve/reject links and a presigned
link to the draft deck, then leave the Step Functions task pending on its task
token. The state's own timeout drives the 24h auto-approve. (Deck pipeline,
governance gate — review_required path.)"""
import json
import os
import urllib.parse

import boto3

s3 = boto3.client("s3")
sns = boto3.client("sns")

REVIEW_TOPIC = os.environ["REVIEW_TOPIC_ARN"]
APPROVAL_BASE_URL = os.environ["APPROVAL_BASE_URL"]
DECK_BUCKET = os.environ["DECK_BUCKET"]


def _link(token, decision):
    qs = urllib.parse.urlencode({"token": token, "decision": decision})
    return f"{APPROVAL_BASE_URL}?{qs}"


def handler(event, context):
    token = event["taskToken"]
    draft_url = s3.generate_presigned_url(
        "get_object",
        Params={"Bucket": DECK_BUCKET, "Key": event["draftKey"]},
        ExpiresIn=7 * 24 * 3600,
    )
    msg = (
        f"Draft deck for {event.get('communityName', event['communityId'])} "
        f"({event['meetupDate']}) is ready — {event.get('itemCount', '?')} items.\n\n"
        f"Preview: {draft_url}\n\n"
        f"APPROVE: {_link(token, 'approve')}\n"
        f"REJECT:  {_link(token, 'reject')}\n\n"
        "No action within the review window auto-approves and publishes."
    )
    sns.publish(TopicArn=REVIEW_TOPIC,
                Subject=f"[Review] {event['deckId']} deck", Message=msg)
    return {"reviewSent": True}
