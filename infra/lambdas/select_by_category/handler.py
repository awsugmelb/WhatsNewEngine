"""Build the deck manifest for a community by ranking ALREADY-SCORED items in a
time window, grouped by category — relevance is computed at read time, never a
flag. Also acts as the schedule guard (proceed only on the last Wednesday of the
month). (Deck pipeline, step 1.)"""
import os
import time
from datetime import datetime, timedelta, timezone

import boto3

ddb = boto3.client("dynamodb")

SCORES_TABLE = os.environ["SCORES_TABLE"]
PRESENTATIONS_TABLE = os.environ["PRESENTATIONS_TABLE"]
COMMUNITIES_TABLE = os.environ["COMMUNITIES_TABLE"]
TOP_K = int(os.environ.get("TOP_K_PER_CATEGORY", "3"))
MIN_SCORE = int(os.environ.get("MIN_SCORE", "60"))


def _is_last_wednesday(now: datetime) -> bool:
    # True when today is a Wednesday and next week is a different month.
    return now.weekday() == 2 and (now + timedelta(days=7)).month != now.month


def _community(cid):
    r = ddb.get_item(TableName=COMMUNITIES_TABLE, Key={"PK": {"S": f"COMMUNITY#{cid}"}})
    it = r.get("Item", {})
    return {
        "communityId": cid,
        "governanceMode": it.get("governanceMode", {}).get("S", "review_required"),
        "name": it.get("name", {}).get("S", cid),
    }


def _already_presented(cid):
    seen = set()
    resp = ddb.query(
        TableName=PRESENTATIONS_TABLE,
        KeyConditionExpression="PK = :p",
        ExpressionAttributeValues={":p": {"S": f"COMMUNITY#{cid}"}},
    )
    for it in resp.get("Items", []):
        seen.add(it["SK"]["S"].split("PRESENTED#", 1)[-1])
    return seen


def handler(event, context):
    cid = event["communityId"]
    force = event.get("force", False)
    now = datetime.now(timezone.utc)
    if not force and not _is_last_wednesday(now):
        return {"proceed": False, "reason": "not the last Wednesday of the month"}

    community = _community(cid)
    presented = _already_presented(cid)

    # Window: since the last meetup (~5 weeks back covers a monthly cadence).
    window_start = (now - timedelta(days=35)).isoformat()

    # Query the byTime GSI for this community, then rank in code (volume is tiny).
    resp = ddb.query(
        TableName=SCORES_TABLE, IndexName="byTime",
        KeyConditionExpression="communityKey = :c AND publishedAt >= :s",
        ExpressionAttributeValues={
            ":c": {"S": f"COMMUNITY#{cid}"}, ":s": {"S": window_start},
        },
    )
    by_cat = {}
    for it in resp.get("Items", []):
        guid = it["SK"]["S"].split("ANN#", 1)[-1]
        if guid in presented:
            continue
        score = int(it["relevanceScore"]["N"])
        flags = {k: v.get("BOOL", False) for k, v in it.get("regionFlags", {}).get("M", {}).items()}
        is_regional = any(flags.values())
        if score < MIN_SCORE and not is_regional:
            continue
        cat = it["primaryCategory"]["S"]
        by_cat.setdefault(cat, []).append({
            "guid": guid, "score": score, "isRegional": is_regional,
            "category": cat,
            "title": it.get("rationale", {}).get("S", ""),  # placeholder; agent re-titles
            "blurb": it.get("suggestedBlurb", {}).get("S", ""),
            "link": "",
        })

    manifest = []
    for cat, rows in sorted(by_cat.items()):
        # region-relevant items are auto-included, then top-K by score
        rows.sort(key=lambda r: (r["isRegional"], r["score"]), reverse=True)
        manifest.append({"category": cat, "items": rows[:TOP_K]})

    total = sum(len(c["items"]) for c in manifest)
    return {
        "proceed": total > 0,
        "communityId": cid,
        "governanceMode": community["governanceMode"],
        "communityName": community["name"],
        "deckId": f"{cid}-{now.date().isoformat()}",
        "meetupDate": now.date().isoformat(),
        "manifest": manifest,
        "itemCount": total,
    }
