# What's New Engine — CDK (Python)

Infrastructure for the platform described in `../docs/DESIGN.md`. Four stacks:

| Stack | Contents |
|---|---|
| `WhatsNew-Storage` | DynamoDB tables (+GSIs), deck S3 bucket (EventBridge-enabled), event bus, SNS topics, agent ECR repo, seeds the Communities table |
| `WhatsNew-AgentCore` | Bedrock AgentCore **Memory** + **Runtime** (one agent, dispatched by `action`) |
| `WhatsNew-Ingestion` | 6-hourly Step Functions: fetch → parse → upsert → salience → score-per-community |
| `WhatsNew-Deck` | Monthly Step Functions: select → render → governance gate → publish + `DeckPublished` event |

## Prerequisites
- Python 3.12, Node.js (for the CDK CLI), Docker (only to build the agent image), an AWS account bootstrapped for CDK.
- `pip install -r requirements.txt`

## Deploy (two-phase — the Runtime needs its image to exist first)

```bash
# 1. Storage first (creates the ECR repo the Runtime will reference)
npx aws-cdk deploy WhatsNew-Storage

# 2. Build + push the ARM64 agent image to that repo
REPO=$(aws ecr describe-repositories --query "repositories[?contains(repositoryName,'agentrepo')].repositoryUri" --output text)
aws ecr get-login-password | docker login --username AWS --password-stdin "${REPO%/*}"
docker buildx build --platform linux/arm64 -t "$REPO:latest" --push agent/

# 3. Deploy the rest (Runtime now resolves the image)
npx aws-cdk deploy WhatsNew-AgentCore WhatsNew-Ingestion WhatsNew-Deck
```

> No Docker? Build the image with the AgentCore starter toolkit / CodeBuild instead and push to the same repo — the stacks only need `:latest` to exist.

## After deploy
- Subscribe an email to the **review** and **failure** SNS topics (Console or `aws sns subscribe`).
- The approve/reject links are served by the `ApprovalCallback` Lambda **Function URL** (auth `NONE`); the URL is a stack output of `WhatsNew-Deck`.
- Trigger an ingestion run manually: `aws stepfunctions start-execution --state-machine-arn <IngestStateMachine arn>`.
- Force a deck build off-schedule: start the Deck state machine with input `{"communityId":"mawsug","force":true}`.

## Known caveats / next steps (first cut)
- **Bedrock region:** `config.py` pins `BEDROCK_REGION=us-west-2`. Confirm your chosen Claude models are available there (or in `ap-southeast-2`) before relying on it.
- **Deck schedule timezone:** the rule fires daily at 22:00 UTC and the `select_by_category` guard proceeds only on the last Wednesday of the month, evaluated in **UTC**. Tighten to AEST if the UTC/AEST day boundary matters.
- **`bedrock:InvokeModel` / `InvokeAgentRuntime`** IAM is scoped with `*` resources in places — tighten to specific model/runtime ARNs for production.
- **Per-community review timeout** is fixed at 24h in the state machine (the `Communities.reviewTimeoutHours` field isn't yet wired into the dynamic timeout).
- Lambda handlers are functional first-pass implementations; the agent's scoring prompt and deck template are the obvious places to iterate.

## Verify locally
```bash
npx aws-cdk synth --quiet   # synthesizes all four stacks with zero errors
```
