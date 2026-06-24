# What's New Engine — Architecture & Design (v2)

A serverless platform that ingests the AWS "What's New" RSS feed, scores each
announcement for relevance to a **user-group community**, and produces curated
outputs (starting with a categorised PowerPoint deck for the Melbourne AWS User
Group). Designed multi-tenant from day one so other user groups — and other
output channels (newsletter, daily Slack) — can reuse the same scored data.

> Design principle: **Step Functions owns deterministic flow; the LLM owns
> judgement.** Parse / hash / write / render / rank is plain Lambda. Decide /
> score / summarise is a model call, packaged as a Bedrock AgentCore agent where
> statefulness and tools add value.

---

## 1. Two pipelines, decoupled

The single weekly pipeline from v1 is split into **two independently scheduled
state machines** plus a future distribution pipeline. They share only DynamoDB
and S3 — no direct coupling.

```
┌── PIPELINE A: INGESTION (every 6 hours) ─────────────────────────────┐
│ EventBridge Scheduler → Step Functions "Ingest"                      │
│   1. FetchFeed        (Lambda)            deterministic               │
│   2. ParseNormalize   (Lambda)            deterministic               │
│   3. UpsertItems      (Map→Lambda+DDB)    deterministic + idempotent  │
│   4. Salience filter  (Lambda)            deterministic pre-filter    │
│   5. ScoreRelevance   (AgentCore agent)   LLM — PER ACTIVE COMMUNITY  │
│        └─ writes per-(community,announcement) scores to DynamoDB      │
└──────────────────────────────────────────────────────────────────────┘
        │ scored data lands in DynamoDB, queryable by time window
        ▼
┌── PIPELINE B: DECK BUILD (monthly: last Wed, fired a few days prior) ─┐
│ EventBridge Scheduler → Step Functions "BuildDeck"                   │
│   1. SelectByCategory (Lambda)   rank already-scored items, dynamic   │
│   2. BuildDeck        (AgentCore Code Interpreter) LLM + render       │
│   3. Governance gate  (feature-flagged: review vs auto-publish)       │
│   4. Publish          (Lambda → S3)                                   │
│   5. Emit event       (EventBridge PutEvents + S3→EventBridge)        │
└──────────────────────────────────────────────────────────────────────┘
        │ "deck published" event
        ▼
┌── PIPELINE C: DISTRIBUTION (future — separate project) ──────────────┐
│ EventBridge rule on the "deck published" event → its own workflow    │
└──────────────────────────────────────────────────────────────────────┘

Future consumers of the SAME scored data (no rebuild needed):
  • Weekly newsletter  → query "most relevant, last 7 days, per community"
  • Daily Slack        → query "most relevant, last 24 hours, per community"
```

Why this split:
- **Cadence mismatch:** ingestion every 6h keeps data fresh for daily/weekly
  consumers; the deck is monthly. Separate schedules, separate failure domains.
- **Scoring belongs at ingest** (your point 2a) so every downstream consumer
  queries pre-scored data and can ask "most relevant in the last 24h" or "since
  our last meetup" without re-running the LLM.

---

## 2. The multi-tenant / dynamic-relevance model (your point 2b)

This is the load-bearing change from v1. Because "most relevant" is **dynamic**
(differs per community, per time window) and the platform will serve **multiple
user groups**, relevance can never be a flag on an announcement record.

The split:

| Concern | Where it lives | Why |
|---|---|---|
| **What the announcement *is*** | `Announcements` table — community-agnostic, objective only (title, text, category, detected regions, salience) | One row of truth, shared by all communities. |
| **How relevant it is** | `Scores` table — one row per **(community, announcement)**, computed at ingest | Relevance is per-community; stored as data, not a flag. |
| **"Most relevant since X"** | **Computed at query time** — rank `Scores` within a time window | Never persisted; always derived. Satisfies "dynamic". |
| **Already presented** | `Presentations` table — per-community log of what each community showed | Replaces the v1 "selected" flag; multi-tenant-safe + auditable. |
| **Community config** | `Communities` table (or AgentCore Memory) — profile, regions, governance mode | Per-tenant settings. |

So a single announcement has **N score rows** (one per active community) and
zero flags. "Most relevant for MAWSUG since the last meetup, by category" is a
query over MAWSUG's score rows filtered by time, ranked in code, minus the
guids already in MAWSUG's `Presentations` log.

---

## 3. DynamoDB data model

All tables on-demand capacity.

**`Announcements`** — canonical, community-agnostic
| Attribute | Example | Notes |
|---|---|---|
| `PK` | `ANN#<guid>` | From RSS `<guid>`. |
| `SK` | `META` | |
| `title`, `link`, `descriptionText`, `publishedAt`, `ingestedAt` | | Core content. |
| `primaryCategory` | `Compute` | From `<category>` taxonomy (see Section 6). |
| `regionsDetected` | `["ap-southeast-2"]` | Regex pass; see Section 5. |
| `regionApplicabilityUnknown` | `true` | Set when text says "additional regions" with no list. |
| `salienceScore` | `78` | **Community-agnostic** "how big a deal" score (GA/launch/expansion/impact). Cheap pre-filter — see Section 4. |
| `contentHash`, `ttl` | | Idempotency + auto-expiry (~180d). |

**`Scores`** — one row per (community, announcement)
| Attribute | Example | Notes |
|---|---|---|
| `PK` | `COMMUNITY#mawsug` | |
| `SK` | `ANN#<guid>` | |
| `relevanceScore` | `82` | Per-community. |
| `regionFlags` | `{syd:true, mel:false}` | |
| `rationale`, `suggestedBlurb`, `confidence` | | For decks/audit. |
| `publishedAt`, `primaryCategory` | (copied) | Denormalised so time/category queries don't join. |
| `modelTier`, `promptVersion`, `scoredAt` | | Reproducibility + cost attribution. |
| GSI **`byTime`** | PK `COMMUNITY#mawsug`, SK `publishedAt` | Drives "last 24h / since last meetup" windows; rank in code. |
| GSI **`byCategoryScore`** | PK `COMMUNITY#mawsug#Compute`, SK `relevanceScore` | Drives "top *k* per category" for the deck. |

**`Presentations`** — per-community history (replaces the flag)
`PK COMMUNITY#mawsug`, `SK PRESENTED#<guid>`, attrs `deckId`, `meetupDate`,
`presentedAt`. "Not already shown" = guid absent here.

**`Communities`** — per-tenant config
`PK COMMUNITY#mawsug`, attrs: `name`, `regionsOfInterest`
(`ap-southeast-2`, `ap-southeast-4`), `governanceMode`
(`review_required` | `auto_publish`), `reviewTimeoutHours` (default `24`),
`profileRef` (pointer to the AgentCore Memory store holding the scoring
rubric), `deckTemplateS3`, `notifyTargets`, `active`.

**`Runs`** — one row per state-machine execution (counts, status, model/prompt
versions, deck S3 key) for observability.

> Volume is tiny (~375 announcements/month — measured, see COST-MODEL.md), so
> these GSIs are about clean access patterns, not throughput. Ranking a few
> hundred rows in a Lambda is free.

---

## 4. Salience pre-filter (cost control for multi-tenancy)

Scoring every announcement against every community at ingest multiplies LLM
cost by the number of communities. To keep that linear and cheap, Step 4 of the
ingestion pipeline computes one **community-agnostic `salienceScore`** per
announcement (deterministic or one cheap LLM pass): is this a GA/launch/major
capability vs a minor tweak or a Marketplace listing?

Only announcements above a salience floor get the full **per-community** scoring
in Step 5. Low-salience items are stored (score 0, reason logged) but skip the
expensive multi-community pass. This caps cost growth as communities are added —
see COST-MODEL.md Section "Multi-community scaling".

---

## 5. Region detection (Sydney + Melbourne)

The RSS feed has **no clean region field** (confirmed by fetching it) — region
availability is in description prose, often only on the linked page. So:

1. **Regex first-pass** (deterministic, in ParseNormalize): match `ap-southeast-2`,
   `ap-southeast-4`, `Asia Pacific (Sydney)`, `Asia Pacific (Melbourne)`. Cheap,
   catches explicit region-launch announcements.
2. **`regionApplicabilityUnknown` flag** for "now available in additional
   regions" with no list.
3. **Agent confirmation** (Step 5): for flagged items, the AgentCore agent calls
   a `fetch_announcement_page` Gateway tool to read the linked page and confirm
   Sydney/Melbourne. (This is one of AgentCore's keep-its-place justifications.)

A region launch/expansion touching Sydney or Melbourne is the MAWSUG hook — it
gets a relevance boost and is an auto-include candidate in deck curation.

---

## 6. Category mapping

The RSS `<category>` taxonomy gives `marketing:marchitecture/<category>`
(`compute`, `database`, `analytics`, `security-identity-compliance`,
`machine-learning`, `storage`, `networking`, `containers`, `serverless`, …).
Fold deterministically into display buckets:

```
Compute   ← compute, containers, serverless, hpc
Database  ← database
Data      ← analytics, big-data
Storage   ← storage
Networking← networking-content-delivery
Security  ← security-identity-compliance
AI / ML   ← machine-learning, generative-ai
Dev & Ops ← developer-tools, devops, management-governance
(Other)   ← fallback
```

The LLM returns `primaryCategory` too; use the taxonomy as default and let the
model override only when it's missing/wrong (record both).

---

## 7. AgentCore placement (unchanged rationale from v1)

AgentCore earns its place in exactly two steps:
- **ScoreRelevance** (ingestion): the agent loads each community's profile from
  **AgentCore Memory**, scores via structured output, and uses the **Gateway**
  `fetch_announcement_page` tool for region confirmation.
- **BuildDeck** (deck pipeline): **Code Interpreter** writes/runs `python-pptx`
  in a sandbox and self-corrects the render.

Everything else is plain Lambda. A leaner v0 can do both with direct
`bedrock:InvokeModel` + a `python-pptx` Lambda layer and lose only the
cross-community memory and self-correcting render.

---

## 8. Deck destination + downstream trigger (your point 1)

`Publish` writes the final deck to S3:
`s3://whatsnew-decks/<community>/<meetup-date>/aws-whats-new.pptx`.

The **decoupling contract** is an event, not a direct call:
- **Primary:** the deck pipeline emits a **custom EventBridge event**
  (`source: whatsnew.deck`, `detail-type: DeckPublished`, detail = `{community,
  deckId, meetupDate, s3Key, itemCount, byCategory}`). The future distribution
  pipeline subscribes with an EventBridge rule. A rich custom event is a cleaner
  contract than a raw S3 notification.
- **Backup/alternative:** enable **S3 → EventBridge** notifications on the
  bucket (`Object Created`, prefix `decks/`) so distribution can trigger off the
  object directly if preferred.

Either way the deck pipeline's job *ends* at "published + event emitted" — exactly
the seam you asked for.

---

## 9. Governance feature flag (your point 4)

Per-community `governanceMode` controls the gate after `BuildDeck`:

- **`auto_publish`** — skip the gate; publish immediately. (For groups that don't
  want the overhead.)
- **`review_required`** (default) — **human approval with a 24h auto-approve
  timeout**, implemented with the Step Functions **callback (task token)**
  pattern:
  1. Write the deck as `…/draft.pptx`; send a review request (SES email / Slack)
     with approve + reject links (API Gateway → Lambda → `SendTaskSuccess`/`SendTaskFailure`).
  2. The state machine waits on `.waitForTaskToken` with a **`HeartbeatSeconds`
     / timeout of `reviewTimeoutHours` (default 24h)**.
  3. **Approve** → publish. **Reject** → archive draft, notify, stop.
  4. **Timeout** (`Catch` `States.Timeout`) → **auto-approve** → publish, and
     record `approvedBy: "auto-timeout"`.

So the default protects quality without letting a busy week block the deck;
flipping one config field gives a hands-off group full automation.

---

## 10. Scheduling, IaC, ops

- **Ingestion:** EventBridge Scheduler, every 6h.
- **Deck:** EventBridge Scheduler — fire a few days before the **last Wednesday
  of the month** (AEST). Cron can't express "last Wednesday" directly; use a
  small Lambda guard (compute the date, exit early if today isn't the target) or
  a monthly schedule that lands in the right window.
- **IaC:** AWS **CDK** — one app defining both state machines, Lambdas, tables +
  GSIs, the AgentCore agent/Gateway/Memory config, the bucket with EventBridge
  enabled, schedules, and the approval API.
- **Error handling:** per-state `Retry`/`Catch`; a catch-all `NotifyFailure`.
  Standard workflows (long-running, low-frequency, auditable).
- **Observability:** AgentCore Observability (OTEL traces of agent reasoning +
  tool calls), Step Functions execution history, CloudWatch alarms on failures
  and "0 items scored / 0 selected".
- **Bedrock region note:** run the agent's model calls in a region where the
  chosen Claude models are available (broadest in us-east-1 / us-west-2; Sydney
  `ap-southeast-2` coverage is growing but verify per-model). Data can live in
  Sydney while a batch job calls Bedrock cross-region.
- **IAM:** least-privilege task roles; agent role scoped to `bedrock:InvokeModel`,
  its Memory store, and Gateway. Public RSS feed needs no secrets.

---

## 11. Cost

Dominated by model tokens, not infrastructure, and **tiny at this volume**. The
full confidence/cost sliding-scale analysis — with the measured token baseline,
methodology, and per-tier tables for your presentation — is in
**[COST-MODEL.md](./COST-MODEL.md)**.

---

## 12. Build order

1. **Ingestion skeleton, no LLM:** Scheduler → SFN → Fetch → Parse → Upsert →
   `Announcements`. Prove ingestion + idempotency at 6h cadence.
2. **Add salience + per-community scoring** (start as plain `InvokeModel`),
   writing `Scores`. Validate against a hand-labelled sample.
3. **Prove the query layer:** "top 24h" and "since last meetup by category" off
   `Scores` — this is what newsletter/Slack will reuse.
4. **Deck pipeline:** Select → `python-pptx` deck → S3 → EventBridge event.
5. **Add governance gate** (task-token + 24h timeout) behind `governanceMode`.
6. **Promote scoring + deck to AgentCore** (Memory, Gateway, Code Interpreter).
7. Dashboards, alarms, second community as a multi-tenancy test.

---

## 13. Open questions for MAWSUG

- **Salience floor & per-community scoring:** score every active community at
  ingest (simple, cost grows with N) vs. lazy per-community scoring on demand?
  (Recommended: score at ingest above a salience floor — see COST-MODEL.md.)
- **Confidence tier:** which tier from COST-MODEL.md to start on? (Given the
  early-career/non-technical audience, the model recommends a high tier — it's
  cheap in absolute terms.)
- **Deck schedule precision:** monthly-with-guard-Lambda vs a cron approximation
  of "last Wednesday".
- **Review channel:** email (SES) or Slack for the approval request?
