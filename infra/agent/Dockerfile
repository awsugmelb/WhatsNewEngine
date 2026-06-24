# AgentCore Runtime requires ARM64 (AWS Graviton).
FROM --platform=linux/arm64 public.ecr.aws/docker/library/python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .

# AgentCore Runtime contract: HTTP server on 8080 (/invocations + /ping),
# provided by bedrock_agentcore.runtime.BedrockAgentCoreApp.
EXPOSE 8080
CMD ["python", "app.py"]
