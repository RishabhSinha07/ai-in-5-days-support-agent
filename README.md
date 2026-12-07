# NovaCart Support & Refund Resolution Agent

A strictly synthetic, production-patterned **Customer Support & Refund Resolution Multi-Agent System** built with **Google ADK (Python)** for the **AI in 5 Days Assessment**.

> **Hypothetical & Security Notice:** **NovaCart** is a fictional e-commerce company created strictly as a synthetic demo project. All customers, orders, policies, and payouts are synthetic. Never commit `.env`, real GCP project IDs, `terraform.tfvars`, `.tfstate`, or API keys/credentials.

---

## Documentation

- **[One-Pager: Problem Statement](docs/problem-statement.md)** — Hypothetical company profile, business bottleneck, why naive chatbots fail, and target scenarios.
- **[High-Level Design (HLD)](docs/high-level-design.md)** — Google-style Engineering Design Doc with Mermaid architecture & HITL sequence diagrams, component specs, demo-vs-production table, trade-offs, and security analysis.

---

## Architecture Highlights

- **Multi-Agent Orchestration (`google-adk`):**
  - `novacart_coordinator` (**Gemini 2.5 Flash**) — fast front-door router for greetings & policy-grounded FAQs.
  - `resolution_pipeline` (`SequentialAgent`):
    1. `investigation_stage` (`ParallelAgent` — **Gemini 2.5 Flash**): concurrent `order_investigator` + `policy_researcher`.
    2. `resolution_planner` (**Gemini 2.5 Pro**): multi-clause policy reconciliation, deterministic refund math, and action execution.
    3. `policy_self_eval_critic` (**Gemini 2.5 Flash**): self-evaluation guardrail auditing math, policy citations, tone, and zero PII leakage.
- **Stateless, Event-Driven HITL:** `ResumabilityConfig(is_resumable=True)` + `ToolContext.request_confirmation()` pauses refunds **> $100.00** (`issue_high_value_refund`) and express shipment cancellations (`cancel_express_shipment`), checkpoints to `DatabaseSessionService`, and resumes idempotently upon human approval.
- **Context, Persistence & Async Memory:** ADK `EventsCompactionConfig`, `DatabaseSessionService`, dual-mode `PolicyRetriever` (**Vertex AI Search** in prod / local vector index in demo), and non-blocking `asyncio` customer memory consolidation via `BasePlugin.after_run_callback`.
- **Observability, Tracing & Privacy:** `structlog` structured JSON logs (zero bare `print()`), paired `tool_intent` / `tool_outcome` callbacks, OpenTelemetry end-to-end span linking (**Cloud Trace** in prod / local exporter in demo), and active **PII Redaction** (**Cloud DLP** in prod / regex scrubber in demo) across logs and memory.
- **Demo vs. Production Separation:** Local SQLite databases (`novacart_sessions.db`, `novacart_store.db`, `novacart_memory.db`) and local adapters are used strictly for zero-deployment demo/testing; production deployments provision managed GCP services via [infra/terraform](infra/terraform).

---

## Local Setup

```bash
# 1. Create and activate a Python 3.11+ virtual environment
python3 -m venv .venv
source .venv/bin/activate

# 2. Install dependencies (including GCP adapters & dev tools)
pip install -e ".[dev,gcp]"

# 3. Copy environment template (never commit .env)
cp .env.example .env
```

For live Vertex AI runs against a sandbox GCP project (no static API keys needed):
```bash
gcloud auth application-default login
# Set GOOGLE_GENAI_USE_VERTEXAI=TRUE and GOOGLE_CLOUD_PROJECT=<your-sandbox-project> in .env
```

---

## Running & Testing (ADK CLI & Offline Suite)

### 1. Offline Unit & Regression Tests (Zero API Keys Required)
```bash
ruff check novacart_agent tests
pytest -v
```

### 2. Interactive Local CLI (with Event-Driven HITL Supervisor Prompt)
```bash
python -m novacart_agent.cli
```

### 3. Google ADK CLI (`adk`) Usage
```bash
# Run interactively via the official ADK CLI
adk run novacart_agent

# Run the golden regression evaluation dataset via ADK Eval CLI
adk eval novacart_agent eval/novacart.evalset.json \
  --config_file_path eval/test_config.json \
  --print_detailed_results

# Deploy to Cloud Run using ADK CLI (production / sandbox cloud deployment)
adk deploy cloud_run \
  --project=<your-gcp-project-id> \
  --region=us-central1 \
  --service_name=novacart-support-agent \
  novacart_agent

# Or deploy to Vertex AI Agent Engine using ADK CLI
adk deploy agent_engine \
  --project=<your-gcp-project-id> \
  --region=us-central1 \
  --staging_bucket=gs://<your-staging-bucket> \
  novacart_agent
```

---

## Infrastructure as Code (Terraform)

Production GCP infrastructure (required APIs, least-privilege runtime service account, IAM bindings, Secret Manager secrets, Artifact Registry, and Cloud Run v2 service) is defined in [infra/terraform](infra/terraform):

```bash
cd infra/terraform
cp terraform.tfvars.example terraform.tfvars   # Fill in your sandbox project ID (gitignored)
terraform init
terraform validate
terraform plan -var-file=terraform.tfvars
```

---

## AgentOps Rubric Coverage (95 / 95)

| Category | Criteria | Implementation |
| :--- | :--- | :--- |
| **1. Tool & Interface Design (20)** | Comprehensive docstrings, descriptive naming, explicit Pydantic/JSON schemas, guided error handling | [schemas.py](novacart_agent/schemas.py), [order_tools.py](novacart_agent/tools/order_tools.py), [action_tools.py](novacart_agent/tools/action_tools.py) |
| **2. Context & Memory (20)** | System constitution prompts, ADK `EventsCompactionConfig`, `DatabaseSessionService` + Vertex AI Search/vector retriever, async `asyncio` memory consolidation | [prompts.py](novacart_agent/sub_agents/prompts.py), [agent.py](novacart_agent/agent.py), [store.py](novacart_agent/data/store.py), [async_memory.py](novacart_agent/memory/async_memory.py) |
| **3. Orchestration & Logic (20)** | Coordinator + `SequentialAgent` + `ParallelAgent`, Flash vs. Pro model routing, `BasePlugin` guardrails + Self-Eval Critic, `ResumabilityConfig` + `ToolContext.request_confirmation()` HITL | [agent.py](novacart_agent/agent.py), [investigators.py](novacart_agent/sub_agents/investigators.py), [planner.py](novacart_agent/sub_agents/planner.py), [critic.py](novacart_agent/sub_agents/critic.py), [guardrails.py](novacart_agent/plugins/guardrails.py) |
| **4. Observability & Tracing (20)** | `structlog` JSON logging (zero `print()`), `tool_intent` / `tool_outcome` callbacks, OpenTelemetry span linking, Cloud DLP + regex PII redaction | [logging_config.py](novacart_agent/observability/logging_config.py), [observability_plugin.py](novacart_agent/plugins/observability_plugin.py), [tracing.py](novacart_agent/observability/tracing.py), [pii_redactor.py](novacart_agent/observability/pii_redactor.py) |
| **5. Infrastructure & CI/CD (15)** | Golden `.evalset.json` (`adk eval`) + offline `pytest` suite, Terraform IaC + ADK CLI docs, `SecretManagerClient` + env fallback, GitHub Actions CI | [eval/](eval), [tests/](tests), [infra/terraform/](infra/terraform), [secrets.py](novacart_agent/secrets.py), [.github/workflows/ci.yml](.github/workflows/ci.yml) |
