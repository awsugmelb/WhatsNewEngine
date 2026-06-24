# What's New Engine

A serverless platform that ingests the [AWS "What's New" RSS feed](https://aws.amazon.com/about-aws/whats-new/recent/feed/),
scores each announcement for relevance to a user-group community (starting with
the **Melbourne AWS User Group**), and generates a categorised PowerPoint deck of
the most relevant items for each meetup.

Built **multi-tenant from day one** so other user groups — and other output
channels (weekly newsletter, daily Slack) — can reuse the same scored data.

> **Design principle:** Step Functions runs the deterministic flow; Amazon
> Bedrock AgentCore (Claude) makes the judgement; the scored data is multi-tenant
> and reusable.

## What it does

1. **Ingest** the AWS What's New feed every 6 hours (fetch → parse → upsert → salience pre-filter).
2. **Score** each announcement *per community* with an LLM — boosting Sydney (`ap-southeast-2`) and Melbourne (`ap-southeast-4`) launches.
3. **Store** scored data in DynamoDB, queryable by time window ("most relevant in the last 24h", "since our last meetup").
4. **Build** a categorised PowerPoint monthly, behind a governance gate (organiser review with 24h auto-approve, or auto-publish), published to S3 with a `DeckPublished` event for downstream consumers.

## Architecture

See **[docs/WhatsNew-Architecture.md](docs/WhatsNew-Architecture.md)** (the Mermaid
diagram renders inline on GitHub) and the ready-to-present slide
**[docs/WhatsNew-Architecture.pptx](docs/WhatsNew-Architecture.pptx)**.

```
AWS What's New ─▶ Ingestion ─▶ DynamoDB ─▶ Deck build ─▶ PowerPoint ─▶ Event ─▶ future
   (RSS)         (Step Fns)   (scored,     (Step Fns)     (in S3)    (newsletter,
                               multi-tenant)                          Slack, …)
        └──── every 6h ────┘            └──── monthly ────┘
                   ▲                            ▲
                   └──── Bedrock AgentCore (Claude) ────┘   ← judgement layer
```

## Repository layout

| Path | What |
|---|---|
| `infra/` | AWS CDK app (Python) — 4 stacks, Lambda handlers, and the AgentCore agent container. See [`infra/README.md`](infra/README.md) to deploy. |
| `docs/DESIGN.md` | Architecture & design (the reasoning behind every decision). |
| `docs/COST-MODEL.md` | Cost & confidence model, grounded in measured feed data. |
| `docs/WhatsNewEngine-CostModel.xlsx` | Interactive cost calculator (editable assumptions). |
| `docs/WhatsNew-Architecture.md` / `.pptx` | Presentation diagram + speaker notes. |

## Deploy

Full instructions in [`infra/README.md`](infra/README.md). Two-phase (the AgentCore
Runtime needs its image to exist first):

```bash
cd infra
pip install -r requirements.txt
npx aws-cdk deploy WhatsNew-Storage           # 1. creates the ECR repo
# 2. build + push the ARM64 agent image (see infra/README.md)
npx aws-cdk deploy WhatsNew-AgentCore WhatsNew-Ingestion WhatsNew-Deck
```

## Status

Deployed and verified end-to-end in **`ap-southeast-2`**: ingestion scores the
feed with Claude (currently **Sonnet 4.6**) and the deck pipeline renders a
PowerPoint to S3. Known refinements: tighten the category mapping (too many items
land in "Other"), add MAWSUG branding to the deck template, and optionally move to
Opus once model access is enabled (the T4/T5 tier in the cost model).
