"""Central configuration for the What's New Engine.

Everything tunable lives here so the stacks stay declarative. See the design and
cost docs under `docs/` for the rationale behind these values.
"""
from dataclasses import dataclass, field


# --- Feed -------------------------------------------------------------------
RSS_FEED_URL = "https://aws.amazon.com/about-aws/whats-new/recent/feed/"

# --- Bedrock ----------------------------------------------------------------
# Claude on Bedrock is invoked via a cross-region INFERENCE PROFILE, not a bare
# model ID. The `au.` profile keeps inference within Australian regions (data
# residency). Sonnet 4.6 is the tier this account currently has access to; to
# move to Opus (T4/T5 in COST-MODEL.md), enable Opus model access in the Bedrock
# console and set this to `au.anthropic.claude-opus-4-8`. List options with
# `aws bedrock list-inference-profiles --region ap-southeast-2`.
SCORING_MODEL_ID = "au.anthropic.claude-sonnet-4-6"
DECK_MODEL_ID = "au.anthropic.claude-sonnet-4-6"
BEDROCK_REGION = "ap-southeast-2"

# --- Relevance / curation ---------------------------------------------------
SALIENCE_FLOOR = 50          # 0-100; below this, items skip per-community scoring
DECK_TOP_K_PER_CATEGORY = 3  # items per category in the deck
DECK_MIN_SCORE = 60          # relevance floor for deck inclusion
ANNOUNCEMENT_TTL_DAYS = 180

# Regions the platform knows how to flag (extend per community).
REGION_PATTERNS = {
    "ap-southeast-2": ["ap-southeast-2", "Asia Pacific (Sydney)", "Sydney"],
    "ap-southeast-4": ["ap-southeast-4", "Asia Pacific (Melbourne)", "Melbourne"],
}

# Display-category mapping from the AWS `<category>` taxonomy slug.
CATEGORY_MAP = {
    "compute": "Compute", "containers": "Compute", "serverless": "Compute", "hpc": "Compute",
    "database": "Database",
    "analytics": "Data", "big-data": "Data",
    "storage": "Storage",
    "networking-content-delivery": "Networking", "networking": "Networking",
    "security-identity-compliance": "Security",
    "machine-learning": "AI / ML", "generative-ai": "AI / ML",
    "developer-tools": "Dev & Ops", "devops": "Dev & Ops", "management-governance": "Dev & Ops",
}
DEFAULT_CATEGORY = "Other"


@dataclass
class CommunitySeed:
    """Seed config written to the Communities table at deploy time."""
    community_id: str
    name: str
    regions_of_interest: list
    governance_mode: str = "review_required"   # or "auto_publish"
    review_timeout_hours: int = 24
    active: bool = True


# Default tenant: Melbourne AWS User Group.
COMMUNITIES = [
    CommunitySeed(
        community_id="mawsug",
        name="Melbourne AWS User Group",
        regions_of_interest=["ap-southeast-2", "ap-southeast-4"],
        governance_mode="review_required",
        review_timeout_hours=24,
    ),
]
