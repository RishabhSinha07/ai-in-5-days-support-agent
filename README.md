# NovaCart Support & Refund Resolution Agent

Synthetic e-commerce customer support and refund resolution multi-agent system built with **Google ADK (Python)** for the **AI in 5 Days Assessment**.

> **Security Notice:** This is a strictly synthetic/toy project. Do not commit `.env`, real GCP project IDs, Terraform state/tfvars, or any API keys/credentials.

## Prerequisites

- **Python >= 3.11** (required for `google-adk`)
- **Google Cloud CLI (`gcloud`)** authenticated with Application Default Credentials (`gcloud auth application-default login`) against a sandbox GCP project with Vertex AI enabled

## Local Setup

```bash
# 1. Create and activate a Python 3.11+ virtual environment
python3 -m venv .venv
source .venv/bin/activate

# 2. Install dependencies
pip install -e ".[dev,gcp]"

# 3. Copy environment template and fill in local values (never commit .env)
cp .env.example .env
```

## Documentation

- [One-Pager: Problem Statement](docs/problem-statement.md)
- [High-Level Design (HLD)](docs/high-level-design.md)

## Status

Project initialized and design docs finalized — ready for implementation.
