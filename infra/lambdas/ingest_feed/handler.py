"""Fetch the AWS What's New RSS feed, normalise each item, and stage the result
in S3. Deterministic — no LLM. (Ingestion pipeline, step 1.)"""
import json
import os
import re
import html
import urllib.request
from datetime import datetime, timezone

import boto3

s3 = boto3.client("s3")

FEED_URL = os.environ["FEED_URL"]
STAGING_BUCKET = os.environ["STAGING_BUCKET"]

# slug -> display category (mirror of config.CATEGORY_MAP; kept local so the
# Lambda has no shared-layer dependency)
CATEGORY_MAP = {
    "compute": "Compute", "containers": "Compute", "serverless": "Compute", "hpc": "Compute",
    "database": "Database", "analytics": "Data", "big-data": "Data", "storage": "Storage",
    "networking-content-delivery": "Networking", "networking": "Networking",
    "security-identity-compliance": "Security", "machine-learning": "AI / ML",
    "generative-ai": "AI / ML", "developer-tools": "Dev & Ops", "devops": "Dev & Ops",
    "management-governance": "Dev & Ops",
}
REGION_PATTERNS = {
    "ap-southeast-2": ["ap-southeast-2", "asia pacific (sydney)", "sydney"],
    "ap-southeast-4": ["ap-southeast-4", "asia pacific (melbourne)", "melbourne"],
}


def _strip_html(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html.unescape(s or ""))).strip()


def _field(block: str, tag: str) -> str:
    m = re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", block, re.S)
    return m.group(1).strip() if m else ""


def _primary_category(raw_categories: str) -> str:
    for token in raw_categories.split(","):
        token = token.strip()
        if "marchitecture/" in token:
            slug = token.split("marchitecture/", 1)[1].strip().lower()
            if slug in CATEGORY_MAP:
                return CATEGORY_MAP[slug]
    return "Other"


def _detect_regions(text: str):
    low = text.lower()
    hits = [region for region, pats in REGION_PATTERNS.items()
            if any(p in low for p in pats)]
    unknown = bool(re.search(r"additional (aws )?regions", low)) and not hits
    return hits, unknown


def handler(event, context):
    run_id = context.aws_request_id
    with urllib.request.urlopen(FEED_URL, timeout=20) as resp:
        xml = resp.read().decode("utf-8", errors="replace")

    raw_key = f"raw/{run_id}.xml"
    s3.put_object(Bucket=STAGING_BUCKET, Key=raw_key, Body=xml.encode("utf-8"))

    items = []
    for block in re.findall(r"<item>(.*?)</item>", xml, re.S):
        guid = _field(block, "guid")
        title = _strip_html(_field(block, "title"))
        desc_html = _field(block, "description")
        desc = _strip_html(desc_html)
        raw_cat = _strip_html(_field(block, "category"))
        link = _field(block, "link")
        pub = _field(block, "pubDate")
        try:
            published_at = datetime.strptime(pub, "%a, %d %b %Y %H:%M:%S %Z") \
                .replace(tzinfo=timezone.utc).isoformat()
        except ValueError:
            published_at = datetime.now(timezone.utc).isoformat()
        regions, unknown = _detect_regions(f"{title} {desc} {raw_cat}")
        items.append({
            "guid": guid, "title": title, "link": link,
            "descriptionText": desc, "publishedAt": published_at,
            "rawCategories": raw_cat, "primaryCategory": _primary_category(raw_cat),
            "regionsDetected": regions, "regionApplicabilityUnknown": unknown,
        })

    items_key = f"items/{run_id}.json"
    s3.put_object(Bucket=STAGING_BUCKET, Key=items_key,
                  Body=json.dumps(items).encode("utf-8"))
    return {"run_id": run_id, "items_key": items_key, "count": len(items)}
