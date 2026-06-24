#!/usr/bin/env python3
"""What's New Engine — CDK app. Four stacks:
  Storage    tables, deck bucket, event bus, SNS topics, agent ECR repo
  AgentCore  Memory + Runtime (one agent, dispatched by action)
  Ingestion  6-hourly fetch -> score-per-community pipeline
  Deck       monthly select -> render -> govern -> publish pipeline
"""
import aws_cdk as cdk

from whatsnew.storage_stack import StorageStack
from whatsnew.agentcore_stack import AgentCoreStack
from whatsnew.ingestion_stack import IngestionStack
from whatsnew.deck_stack import DeckStack

app = cdk.App()
env = cdk.Environment()  # account/region resolved from the CLI at deploy time
image_tag = app.node.try_get_context("agentImageTag") or "latest"

storage = StorageStack(app, "WhatsNew-Storage", env=env)
agentcore = AgentCoreStack(app, "WhatsNew-AgentCore",
                           storage=storage, image_tag=image_tag, env=env)
IngestionStack(app, "WhatsNew-Ingestion",
               storage=storage, agentcore=agentcore, env=env)
DeckStack(app, "WhatsNew-Deck",
          storage=storage, agentcore=agentcore, env=env)

app.synth()
