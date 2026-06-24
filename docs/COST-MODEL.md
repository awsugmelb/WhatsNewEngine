# Cost & Confidence Model

Cost analysis for the relevance-scoring step, modelled as a **sliding scale of
confidence** — cheaper/faster vs more rigorous/accurate. Built for two purposes:
to choose an operating tier, and to use as a worked example in a presentation on
when paying for confidence is worth it.

> **TL;DR for the talk.**
> 1. At this volume the *entire* spectrum from cheapest to most paranoid is
>    **~$0.75 to ~$21 per community per month**. Accuracy is essentially free.
> 2. So for an early-career / non-technical audience — where a wrong or
>    hallucinated announcement costs credibility — **buy the high tier**. The
>    decision that matters for cost isn't the model, it's **how many communities
>    × how many LLM passes**, not the per-item token price.
> 3. The analysis itself cost ~1 minute and $0 (one feed fetch). Going further
>    (exact tokenizer calibration) would cost more than the precision is worth at
>    this spend. **Match analysis effort to decision stakes** — that's the
>    transferable lesson.

---

## 1. Data gathered (so the model isn't guesswork)

Measured live on **2026-06-23** by fetching the real feed
(`https://aws.amazon.com/about-aws/whats-new/recent/feed/`) and analysing it —
no assumptions:

| Metric | Measured value | Method |
|---|---|---|
| Feed window | 100 items across 8 days | counted `<item>` elements + distinct `pubDate` days |
| **Volume** | **~12.5 announcements/day → ~375/month** | items ÷ distinct days |
| Title length | avg 77 chars | HTML-stripped |
| Description length | avg 1,445 chars (median 1,431) | HTML entities decoded, tags stripped |
| Category taxonomy | avg 80 chars | per item |
| **Scorable content/item** | **~1,600 chars** | title + description + category |
| **Input tokens/item (content)** | **~400** | chars ÷ 4 (standard English-prose heuristic) |

**Token-estimate caveat (state this in the talk):** `chars ÷ 4` is the common
approximation. It tends to slightly *over*estimate for prose and *under*estimate
for code/JSON. For a precise figure you'd call the model's `count_tokens`
endpoint — but see Section 9 on why that's not worth it here.

---

## 2. Pricing (Amazon Bedrock, on-demand)

Bedrock bills Claude models **per token**, at rates matching the first-party
Claude API. Model IDs carry an `anthropic.` prefix on Bedrock:

| Model | Bedrock model ID | Input $/1M | Output $/1M |
|---|---|---|---|
| Claude Haiku 4.5 | `anthropic.claude-haiku-4-5` | $1.00 | $5.00 |
| Claude Sonnet 4.6 | `anthropic.claude-sonnet-4-6` | $3.00 | $15.00 |
| Claude Opus 4.8 | `anthropic.claude-opus-4-8` | $5.00 | $25.00 |

Caveats to verify before committing: (a) Bedrock **regional** pricing can differ
slightly and not every model is available in `ap-southeast-2` (Sydney) —
broadest coverage is us-east-1 / us-west-2; a batch job can call Bedrock
cross-region while data lives in Sydney. (b) Prices move; re-check the
[Bedrock pricing page](https://aws.amazon.com/bedrock/pricing/).

---

## 3. Per-scoring-call assumptions

| Quantity | Value | Basis |
|---|---|---|
| Input — announcement content | ~400 tok | measured (Section 1) |
| Input — system prompt + rubric + JSON schema | ~600 tok | estimate (structured-output instructions + community profile) |
| **Base input / call** | **~1,000 tok** | |
| **Output / call** | **~200 tok** | score + confidence + category + region flags + 1-sentence rationale + short blurb |
| Page-grounding add-on | +1,800 input tok | trimmed text of the linked announcement page, for region/detail confirmation |
| Self-consistency | ×3 calls | 3 independent scores, take the majority/median |

Monthly volume **V = 375 items/community** (no salience filter; conservative).

---

## 4. The confidence tiers

Each tier adds one confidence technique. Higher tier = more ways a wrong score
gets caught before it reaches the audience.

| Tier | Technique | What it buys |
|---|---|---|
| **T0** | Haiku, single pass | Cheapest. Fine for triage, risky for a curated deck. |
| **T1** | Sonnet, single pass | Solid general scoring. |
| **T2** | Sonnet + page-grounding | Confirms Sydney/Melbourne availability from the source page → fewer region mistakes. |
| **T3** | Opus, single pass | Best single-model judgement. |
| **T4** | Opus + page-grounding | Best judgement + grounded region/detail facts. |
| **T5** | Opus + grounding + 3× self-consistency | Catches the model's own variance; flags low-agreement items. |
| **T6** | T5 + human approval (the Section 9 governance gate) | Human catches what the model can't. $ = T5; adds the review step. |

---

## 5. Cost per tier — one community, 375 items/month

| Tier | Input tok/item | Cost/item | **$/month (1 community)** |
|---|---|---|---|
| T0 — Haiku ×1 | 1,000 | $0.0020 | **$0.75** |
| T1 — Sonnet ×1 | 1,000 | $0.0060 | **$2.25** |
| T2 — Sonnet + grounding | 2,800 | $0.0114 | **$4.28** |
| T3 — Opus ×1 | 1,000 | $0.0100 | **$3.75** |
| T4 — Opus + grounding | 2,800 | $0.0190 | **$7.13** |
| T5 — Opus + grounding ×3 | 2,800 (×3) | $0.0570 | **$21.38** |
| T6 — T5 + human review | — | $0.0570 | **$21.38** + review time |

The whole ladder fits in a single coffee's worth of spend per month.

---

## 6. Multi-community scaling (the real cost lever)

Scoring runs **per active community**, so cost scales ~linearly with the number
of communities. The **salience pre-filter** (DESIGN.md Section 4) keeps only ~40% of
items above the floor for full per-community scoring — the rest are stored
cheaply. That's the difference between the two blocks below.

**Tier 4 (Opus + grounding), $/month:**

| Communities | Score everything (375/comm) | With salience floor (~150/comm) |
|---|---|---|
| 1 | $7 | $3 |
| 5 | $36 | $14 |
| 20 | $143 | $57 |
| 50 | $356 | $143 |

Takeaway for the talk: **the token price per item is the boring variable.** What
actually moves the bill is a design choice (salience floor) and a scaling
variable (community count) — a 2× difference from the filter, and a 50× range
from tenancy. Optimise the architecture, not the per-token rate.

---

## 7. Deck build + infrastructure (both negligible)

- **Deck build (monthly, per community):** one Opus pass to polish blurbs over
  ~30 selected items (~$0.30) + an AgentCore Code Interpreter session to render
  the `.pptx` (a few cents) ≈ **~$0.50/deck**.
- **Infrastructure:** Step Functions Standard (~120 ingest runs/month), Lambda
  (seconds), DynamoDB on-demand (tiny ops), S3, EventBridge, AgentCore Runtime
  (short consumption-billed sessions) ≈ **$1–3/month total, independent of tier.**

So for MAWSUG today (1 community), **all-in T4 ≈ $10/month; T5 ≈ $25/month.**

---

## 8. The prompt-caching lever (free ~25–40% off)

The ~600-token system prompt + rubric is **identical across every item and every
community**. With Bedrock prompt caching it's written once and read at ~0.1× for
the rest of the run — cutting the input side of every input-heavy tier by roughly
a quarter to a third. Worth turning on; the numbers above are the *uncached*
(conservative) figures, so real spend is a bit lower.

---

## 9. Economics of the analysis itself (the meta-point for the talk)

You asked me to record what the analysis cost vs. assuming — because that
trade-off *is* the lesson.

**What measuring cost:** one HTTP fetch of the public feed + ~1 minute of parsing.
$0, no API calls. It gave a volume figure (~12.5/day) and a token figure
(~400/item) grounded in reality.

**What assuming would have cost:** a plausible guess — "~50 announcements/day at
~1,000 tokens each" — overstates volume ~4× and tokens ~2.5×, inflating the
estimate ~**10×**. At these absolute numbers it wouldn't have changed the
decision (still cheap), but on a bigger system that 10× is the difference between
"approve" and "escalate to the CFO."

**Where the diminishing returns kick in:** the next increment of accuracy —
calibrating chars→tokens with the real tokenizer (`count_tokens`) — costs a few
API calls and ~10 minutes to shave the token estimate from ±20% to maybe ±5%. At
a total spend of **<$25/month**, that precision can't change any decision (the
choice is between "$3 and $21," and ±20% doesn't move which tier you'd pick). So
we **stopped at the back-of-envelope** — deliberately.

**The transferable rule:** match analysis effort to decision stakes. The
dominant uncertainty here isn't tokens-per-item anyway — it's *number of
communities* and *number of passes* (Section 6), which swing cost 50×. Spend your
analysis budget on the variable that actually moves the answer.

---

## 10. Recommendation

Given the audience (early-career / non-technical, where a wrong fact is costly)
and that **the most rigorous tier is ~$21/community/month**:

- **Start MAWSUG on T4 or T5** (Opus + grounding, optionally 3× self-consistency)
  with the **T6 human-approval gate** on (governance flag `review_required`,
  24h auto-approve — DESIGN.md Section 9). Confidence is cheap; buy it.
- **Turn on the salience floor + prompt caching** from the start — they keep cost
  flat as other user groups join.
- Revisit the tier only if community count climbs into the dozens, at which point
  Section 6 (filter + tenancy) — not the model choice — is where you tune.

*All figures are order-of-magnitude estimates from the measured baseline in Section 1;
validate against live Bedrock pricing and a `count_tokens` sample before
budgeting if the platform grows.*
