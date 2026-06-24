"""What's New Engine agent — runs on Amazon Bedrock AgentCore Runtime.

One runtime, dispatched by `action`:
  - "score":      LLM relevance scoring of a batch of announcements for a community.
  - "build_deck": render the curated manifest into a .pptx and upload to S3.

The runtime contract (HTTP /invocations + /ping on :8080) is handled by
BedrockAgentCoreApp.
"""
import io
import json
import os
import re
import urllib.request

import boto3
from bedrock_agentcore.runtime import BedrockAgentCoreApp

app = BedrockAgentCoreApp()

BEDROCK_REGION = os.environ.get("BEDROCK_REGION", "us-west-2")
SCORING_MODEL_ID = os.environ.get("SCORING_MODEL_ID", "anthropic.claude-opus-4-8")
bedrock = boto3.client("bedrock-runtime", region_name=BEDROCK_REGION)
s3 = boto3.client("s3")

SCORING_SYSTEM = """You score AWS "What's New" announcements for relevance to a \
specific AWS user-group community. Audience skews early-career and non-technical, \
so accuracy and clear plain-language matter. Weighting:
- Highest: GA/launch/expansion that adds the community's regions of interest.
- High: broad developer/architect interest (serverless, containers, databases, \
data/analytics, security, generative AI, cost/free-tier, developer experience).
- Lower: previews (note but rank below GA), niche enterprise-only items.
- Penalise: other-geography region items, Marketplace listings, partner news.
Return STRICT JSON only, no prose."""


def _converse(system: str, user: str, max_tokens: int = 3000) -> str:
    resp = bedrock.converse(
        modelId=SCORING_MODEL_ID,
        system=[{"text": system}],
        messages=[{"role": "user", "content": [{"text": user}]}],
        inferenceConfig={"maxTokens": max_tokens, "temperature": 0},
    )
    return resp["output"]["message"]["content"][0]["text"]


def _parse_json(text: str):
    text = re.sub(r"^```(json)?|```$", "", text.strip(), flags=re.M).strip()
    return json.loads(text)


def _fetch_page_snippet(url: str, limit: int = 4000) -> str:
    try:
        with urllib.request.urlopen(url, timeout=10) as r:
            raw = r.read().decode("utf-8", errors="replace")
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw))[:limit]
    except Exception:
        return ""


def score(payload):
    community = payload["community"]
    regions = community.get("regionsOfInterest", [])
    items = payload["items"]

    # Ground region-ambiguous items by reading the linked page.
    for it in items:
        if it.get("regionApplicabilityUnknown") and it.get("link"):
            it["pageSnippet"] = _fetch_page_snippet(it["link"])

    def _fallback(chunk, reason):
        return [{"guid": it["guid"], "relevanceScore": 0, "confidence": 0,
                 "primaryCategory": it.get("primaryCategory", "Other"),
                 "regionFlags": {}, "rationale": f"scoring error: {reason}",
                 "suggestedBlurb": it["title"]} for it in chunk]

    # Chunk so each Converse call's JSON output stays well within maxTokens —
    # otherwise a large batch truncates and the whole response fails to parse.
    BATCH = 15
    scores = []
    for i in range(0, len(items), BATCH):
        chunk = items[i:i + BATCH]
        user = json.dumps({
            "community": {"name": community.get("name"), "regionsOfInterest": regions},
            "regionFlagKeys": regions,
            "instructions": (
                "For each item return: guid, relevanceScore (0-100), confidence (0-100), "
                "primaryCategory, regionFlags (object keyed by the regionFlagKeys, boolean), "
                "rationale (one sentence), suggestedBlurb (<=240 chars, plain language). "
                "Respond as {\"scores\": [ ... ]}."
            ),
            "items": chunk,
        })
        try:
            out = _parse_json(_converse(SCORING_SYSTEM, user, max_tokens=8000))
            scores.extend(out.get("scores", []))
        except Exception as e:
            scores.extend(_fallback(chunk, e))
    return {"scores": scores}


def build_deck(payload):
    from pptx import Presentation
    from pptx.util import Inches, Pt

    name = payload.get("communityName", payload["communityId"])
    manifest = payload["manifest"]
    prs = Presentation()

    # Title slide
    s = prs.slides.add_slide(prs.slide_layouts[0])
    s.shapes.title.text = "AWS What's New"
    s.placeholders[1].text = f"{name} — {payload.get('deckId', '')}"

    # Agenda
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "This month's categories"
    tf = s.placeholders[1].text_frame
    tf.text = ", ".join(c["category"] for c in manifest) or "No items"

    slides = 2
    for cat in manifest:
        sec = prs.slides.add_slide(prs.slide_layouts[2])
        sec.shapes.title.text = cat["category"]
        slides += 1
        for it in cat["items"]:
            cs = prs.slides.add_slide(prs.slide_layouts[1])
            badge = "  ✅ Available in your region" if it.get("isRegional") else ""
            cs.shapes.title.text = (it.get("blurb") or it.get("title") or it["guid"])[:120]
            body = cs.placeholders[1].text_frame
            body.text = f"{cat['category']}{badge}"
            if it.get("link"):
                p = body.add_paragraph()
                p.text = it["link"]
                p.font.size = Pt(12)
            slides += 1

    buf = io.BytesIO()
    prs.save(buf)
    buf.seek(0)
    s3.put_object(Bucket=payload["s3_bucket"], Key=payload["s3_key"], Body=buf.getvalue())
    return {"s3_key": payload["s3_key"], "slides": slides}


@app.entrypoint
def invoke(payload, context=None):
    action = (payload or {}).get("action")
    if action == "score":
        return score(payload)
    if action == "build_deck":
        return build_deck(payload)
    return {"error": f"unknown action: {action}"}


if __name__ == "__main__":
    app.run()
