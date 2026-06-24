# What's New Engine — architecture diagram (for the talk)

Two deliverables:
- **`WhatsNew-Architecture.pptx`** — a ready-to-drop slide (edit in PowerPoint/Keynote).
- The Mermaid below — paste into <https://mermaid.live> to view/export a PNG/SVG, or it renders inline on GitHub / VS Code.

## The one-line story
> **Step Functions runs the deterministic flow; Bedrock AgentCore (Claude) makes the judgement; the scored data is multi-tenant and reusable.**

```mermaid
flowchart LR
  RSS["AWS What's New<br/>RSS feed"]

  subgraph INGEST["🔁 INGESTION · every 6 hours · Step Functions"]
    direction LR
    F[Fetch] --> P[Parse] --> U[Upsert] --> SAL[Salience<br/>pre-filter] --> SC[Score]
  end

  DDB[("DynamoDB<br/>Announcements (canonical)<br/>+ per-community Scores<br/>+ Presentations + Communities")]

  subgraph DECK["📅 DECK BUILD · monthly (last Wed) · Step Functions"]
    direction LR
    SEL[Select<br/>rank in time window] --> BLD[Render deck] --> GOV{Govern} --> PUB[Publish]
  end

  AC[["🧠 Amazon Bedrock AgentCore — Runtime<br/>Claude Sonnet 4.6 / Opus · scoring + deck generation · Memory"]]

  S3[("PowerPoint<br/>in S3")]
  EVT[["EventBridge:<br/>DeckPublished"]]
  FUT["future consumers<br/>newsletter · daily Slack · distribution"]

  RSS --> F
  SC -->|"per-community scores"| DDB
  DDB -->|"most relevant since last meetup"| SEL
  PUB --> S3 --> EVT --> FUT

  SC -. uses .-> AC
  BLD -. uses .-> AC

  GOV -.->|"review_required<br/>(+24h auto-approve)"| PUB
  GOV -.->|"auto_publish"| PUB

  classDef sfn fill:#CD2264,color:#fff,stroke:#CD2264;
  classDef data fill:#3334B9,color:#fff,stroke:#3334B9;
  classDef ai fill:#01A88D,color:#fff,stroke:#01A88D;
  classDef store fill:#7AA116,color:#fff,stroke:#7AA116;
  classDef evt fill:#E7157B,color:#fff,stroke:#E7157B;
  class F,P,U,SAL,SC,SEL,BLD,GOV,PUB sfn;
  class DDB data;
  class AC ai;
  class S3 store;
  class EVT,FUT evt;
```

## How to walk the audience through it (left → right)
1. **AWS publishes** ~12 announcements/day to the What's New RSS feed.
2. **Every 6 hours**, a Step Functions workflow fetches, normalises, and stores them — then a cheap **salience filter** decides which are worth the expensive step.
3. **Scoring is the only LLM step**: the AgentCore agent (Claude) rates each announcement *for this community* — boosting Sydney/Melbourne launches — and writes a score row per community.
4. Scores live in **DynamoDB**, queryable any time ("most relevant in the last 24h", "since our last meetup") — which is why a newsletter or Slack bot can reuse the exact same data later.
5. **Monthly**, a second workflow ranks the scored items, the agent **renders the PowerPoint**, a **governance gate** (review with 24h auto-approve, or auto-publish) decides, and it lands in **S3**.
6. Publishing emits a **DeckPublished event** — the clean hand-off point for the future distribution pipeline.

**Key talking point:** the deterministic plumbing (Step Functions) is separated from the judgement (the LLM). That makes it cheap, debuggable, and reusable — the model is only invoked where judgement is actually needed.
