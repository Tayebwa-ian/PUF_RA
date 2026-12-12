# Minimal client image for the FAITH HPC screening job (TASK-018).
# python:3.12-slim + the OpenAI client; the repo is bind-mounted at runtime.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1
RUN pip install --no-cache-dir "openai>=1.0.0"
WORKDIR /workspace
CMD ["python"]
