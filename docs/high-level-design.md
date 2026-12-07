# High-Level Design (HLD): NovaCart Support & Refund Resolution Agent

| Field | Details |
| :--- | :--- |
| **Title** | NovaCart Support & Refund Resolution Multi-Agent System |
| **Author** | Rishabh Sinha |
| **Status** | Final — Approved for Implementation |
| **Created / Updated** | 2026-12-05 / 2026-12-07 |
| **Tech Stack** | Python 3.11+, Google ADK (`google-adk`), Vertex AI (Gemini 2.5 Flash & Pro), Pydantic, SQLite/SQLAlchemy, OpenTelemetry, `structlog`, Terraform |
| **Related Docs** | [One-Pager: Problem Statement](./problem-statement.md) |

> **Hypothetical & Synthetic Disclaimer:** NovaCart is a **fictional e-commerce company**. All orders, customers, policy clauses, and transactions in this system are strictly synthetic and designed for local development, automated evaluation, and demonstrating production AgentOps patterns.

---

## 1. Context & Scope

As outlined in the [Problem Statement](./problem-statement.md), NovaCart faces high support volume driven by multi-step order, shipping, and refund disputes. This document defines the high-level architecture of an **ADK-Python multi-agent system** that automates end-to-end investigation and resolution while enforcing:

- Strict tool contracts and guided error recovery.
- Persistent multi-turn state, history compaction, and non-blocking memory consolidation.
- Multi-agent orchestration with strategic model routing.
- Deterministic guardrails, LLM self-evaluation, and Human-in-the-Loop (HITL) financial controls.
- Structured JSON logging (intent vs. outcome), OpenTelemetry tracing, and PII redaction.
- Automated regression evaluation, Infrastructure as Code (Terraform), and secure secret injection.

---

## 2. Goals & Non-Goals

### Goals
1. **Production-Grade Multi-Agent Orchestration:** Replace monolithic prompting with composable ADK patterns (`Coordinator` + `SequentialAgent` + `ParallelAgent`) and intentional `Flash` vs. `Pro` model routing.
2. **Financial Safety via HITL:** Guarantee that no refund exceeding `$100.00` (`NOVACART_HITL_REFUND_THRESHOLD_USD`) and no express shipment cancellation executes without explicit human confirmation.
3. **Privacy-by-Default Pipeline:** Scrub PII (emails, phone numbers, card digits, street addresses) before writing to structured logs or persistent memory.
4. **Production Cloud Architecture with Local Demo Fallbacks:** Design around managed Google Cloud services (**Vertex AI Agent Engine / Cloud Run**, **Cloud SQL PostgreSQL**, **Vertex AI Search**, **Cloud DLP**, **Cloud Trace**, **Cloud Logging**, **Secret Manager**, provisioned via **Terraform IaC**). Strictly because this is a **non-production demo/assessment project**, every cloud adapter also supports a lightweight local backend (SQLite, local policy index, regex PII scrubber, console/file OTel exporter, env fallback) so the full agent and `pytest` suite can be exercised locally without deploying paid cloud infrastructure.
5. **Measurable Quality:** Provide a golden dataset (`adk eval`) and an offline `pytest` regression suite validating tool trajectories, schemas, error recovery, guardrails, PII redaction, and HITL gates.

### Non-Goals
- Building a custom frontend web UI (standard ADK CLI `adk run` and a lightweight Python CLI runner are sufficient).
- Deploying live Terraform infrastructure into cloud environments as part of local development (IaC is authored and validated as a deployment-ready blueprint).
- Integrating with real payment gateways, carrier APIs, or external production databases.

---

## 3. System Overview & High-Level Architecture

### 3.1 Logical Component Diagram

*Solid numbered arrows (**1 → 11**) trace the primary request lifecycle from top to bottom; dashed arrows represent supporting persistence, secrets, and telemetry connections.*

```mermaid
flowchart TD
    User["Customer / CLI Runner (adk run / Python CLI)"] -->|"1. Submit query"| App["ADK App (ResumabilityConfig + EventsCompactionConfig + Plugins)"]

    subgraph PluginLayer["Cross-Cutting ADK BasePlugin Layer"]
        Guard["Security & Policy Guardrail Plugin (before/after_model, before_tool)"]
        Obs["Observability & Lifecycle Plugin (Intent vs. Outcome Logs, OTel, after_run)"]
    end

    App -->|"2. Check guardrails & start OTel span"| PluginLayer
    PluginLayer -->|"3. Forward turn"| Coord["Coordinator Agent (Gemini 2.5 Flash)"]

    Coord -->|"4a. General FAQ / greeting"| DirectReply["Direct Policy-Safe Response"]
    Coord -->|"4b. Order / refund dispute"| Seq["Sequential Resolution Pipeline (SequentialAgent)"]

    subgraph SeqPipe["SequentialAgent Stages"]
        ParStage["Stage 1: Parallel Investigation (ParallelAgent)"]
        OrdInv["Order & Shipment Investigator (Gemini 2.5 Flash)"]
        PolRes["Policy & Loyalty Researcher (Gemini 2.5 Flash)"]
        Planner["Stage 2: Resolution & Action Planner (Gemini 2.5 Pro)"]
        Critic["Stage 3: Policy & Quality Self-Eval Critic (Gemini 2.5 Flash)"]

        ParStage -->|"5a. Lookup order & shipment"| OrdInv
        ParStage -->|"5b. Search policy & loyalty"| PolRes
        OrdInv -->|"6a. Write order_findings"| Planner
        PolRes -->|"6b. Write policy_findings"| Planner
        Planner -->|"9. Write draft_resolution"| Critic
    end

    Seq -->|"5. Start parallel lookup"| ParStage

    subgraph Tools["Validated Tool Layer (Pydantic Schemas + Guided Error Recovery + Idempotency)"]
        ReadTools["Read & Compute Tools: lookup_customer_order, check_shipment_tracking_status, search_return_policy_clauses, get_customer_loyalty_tier, calculate_refund_eligibility"]
        SafeWrite["Auto Action Tools (<= $100): issue_standard_refund, issue_store_credit, escalate_billing_dispute"]
        HitlWrite["HITL-Gated Tools (> $100 / Express): issue_high_value_refund, cancel_express_shipment"]
    end

    OrdInv -->|"5a. Read tools"| ReadTools
    PolRes -->|"5b. Read tools"| ReadTools
    Planner -->|"7a. Calculate eligibility"| ReadTools
    Planner -->|"7b. Auto-execute"| SafeWrite
    Planner -->|"7c. High-stakes action"| HitlWrite
    HitlWrite -->|"8a. Pause (request_confirmation)"| Human["Human Supervisor Confirmation Gate"]
    Human -->|"8b. Approve / reject & resume"| HitlWrite

    Critic -->|"10. Verified final response"| FinalOut["Final Response to User (after_model PII check)"]

    subgraph DataInfra["Persistence, Async Memory, PII Redaction, Secrets & Telemetry"]
        SessionDB[("ADK Session DB (DatabaseSessionService: SQLite / PostgreSQL)")]
        OrderDB[("Order & Refund Ledger DB (novacart_store.db)")]
        PolicyStore[("Policy Vector Store / Vertex AI Search")]
        AsyncMem["Async Memory Consolidator (asyncio task)"]
        PIIScrub["PII Redactor (Cloud DLP / Local Regex)"]
        MemDB[("Customer Memory Store (novacart_memory.db)")]
        Secrets["SecretManagerClient (GCP Secret Manager / Env Fallback)"]
        Telemetry["Structured JSON Logs + OpenTelemetry (Cloud Trace / Local Exporter)"]
    end

    FinalOut -->|"11. after_run_callback (non-blocking)"| AsyncMem
    AsyncMem -.->|"Scrub PII"| PIIScrub
    PIIScrub -.->|"Persist preference"| MemDB
    Obs -.->|"Scrub PII before emit"| PIIScrub
    PIIScrub -.->|"Emit JSON logs & spans"| Telemetry
    App -.->|"Load / save session & compaction"| SessionDB
    ReadTools -.->|"Query orders"| OrderDB
    ReadTools -.->|"Search policies"| PolicyStore
    SafeWrite -.->|"Idempotent write"| OrderDB
    HitlWrite -.->|"Idempotent write"| OrderDB
    Tools -.->|"Fetch runtime secrets"| Secrets
```

### 3.2 End-to-End Request & HITL Sequence Flow

```mermaid
sequenceDiagram
    autonumber
    participant U as User / Supervisor CLI
    participant P as ADK Plugins (Guardrail + Obs + PII)
    participant C as Coordinator (Flash)
    participant Inv as Parallel Investigators (Flash)
    participant Pl as Resolution Planner (Pro)
    participant Cr as Self-Eval Critic (Flash)
    participant DB as Order & Policy Stores
    participant Mem as Async Memory Task

    U->>P: Refund order ORD-1002 ($280 headphones), email jane@example.com
    P->>P: Scrub PII for logs/telemetry + check prompt-injection rules
    P->>C: Forward invocation (OTel root span started)
    C->>Inv: Route to Sequential Resolution Pipeline
    par Order & Shipment Investigation
        Inv->>DB: lookup_customer_order(ORD-1002) + check_shipment_tracking_status
    and Policy & Loyalty Research
        Inv->>DB: search_return_policy_clauses + get_customer_loyalty_tier(order_id=ORD-1002)
    end
    Inv-->>Pl: Structured facts written to session state
    Pl->>Pl: calculate_refund_eligibility ($280.00, exceeds $100 threshold)
    Note over Pl,U: Phase 1 - HITL Pause
    Pl->>P: before_tool_callback logs tool_intent (issue_high_value_refund, $280)
    Pl->>U: ToolContext.request_confirmation (Approve $280 refund for ORD-1002?)
    Pl->>P: after_tool_callback logs tool_outcome (awaiting_human_confirmation)
    Note over U,Pl: Run 1 exits immediately & checkpoints to SessionDB (stateless, event-driven)
    Note over U,Pl: Phase 2 - Event-Driven HITL Resume (seconds or hours later)
    U->>Pl: Resume event (session_id + invocation_id + confirmed=True)
    Pl->>P: before_tool_callback logs tool_intent (resume issue_high_value_refund)
    Pl->>DB: Verify idempotency (refund_status == none) and record refund in ledger
    Pl->>P: after_tool_callback logs tool_outcome (status=approved, refund_id=REF-...)
    Pl->>Cr: Draft customer resolution response
    Cr->>Cr: Verify math, policy citations, tone, zero PII (pass-through if clarifying/HITL)
    Cr-->>U: Final verified response (OTel spans flushed)
    P-->>Mem: after_run_callback spawns background asyncio task for redacted preference memory
```

---

## 4. Detailed Component Design

### 4.1 Orchestration & Multi-Agent Patterns

To avoid brittle monolithic prompts, orchestration uses three composable ADK primitives inside `google.adk.agents`:

| Agent Component | ADK Primitive | Model | Responsibility |
| :--- | :--- | :--- | :--- |
| **`novacart_coordinator`** | `LlmAgent` | `gemini-2.5-flash` | Entry point carrying NovaCart's constitution. Handles greetings and general store FAQs directly (grounded via `search_return_policy_clauses`); immediately transfers any order/shipment/refund dispute to `resolution_pipeline`. |
| **`investigation_stage`** | `ParallelAgent` | *(container)* | Runs order/shipment investigation and policy/loyalty lookup concurrently to minimize latency. |
| **`order_investigator`** | `LlmAgent` | `gemini-2.5-flash` | Extracts order/customer IDs, fetches order + shipment status, writes findings to session state (`output_key="order_findings"`). |
| **`policy_researcher`** | `LlmAgent` | `gemini-2.5-flash` | Queries synthetic policy vector index / Vertex AI Search and customer loyalty tier (accepts `customer_id` **or** `order_id` so it has zero dependency on `order_investigator`), writes findings to `output_key="policy_findings"`. |
| **`resolution_planner`** | `LlmAgent` | `gemini-2.5-pro` | Performs multi-constraint reasoning across optional state keys `{order_findings?}` + `{policy_findings?}`, calculates exact refund/restocking amounts, and invokes action tools (including HITL-gated tools). Writes draft reply to `output_key="draft_resolution"`. |
| **`policy_self_eval_critic`** | `LlmAgent` | `gemini-2.5-flash` | Audits `{draft_resolution?}` across three valid output modes: *(a)* completed resolutions (verifies math, policy citations, tone, zero raw PII), *(b)* clarification / guided error-recovery questions, and *(c)* HITL pending/rejected confirmations (passes through cleanly without fabricating missing fields). |
| **`resolution_pipeline`** | `SequentialAgent` | *(container)* | Enforces deterministic stage ordering: `investigation_stage` → `resolution_planner` → `policy_self_eval_critic`. |

**State Interpolation & Strategic Model Routing:** Downstream instructions use ADK's optional `{key?}` state syntax (`{order_findings?}`, `{policy_findings?}`, `{draft_resolution?}`) so missing state keys never trigger runtime `KeyError` crashes. Model identifiers are centralized in `config.py` (`NOVACART_FAST_MODEL=gemini-2.5-flash`, `NOVACART_REASONING_MODEL=gemini-2.5-pro`). High-volume I/O tasks (triage, parallel lookups, self-eval critique) use **Flash** for low latency and cost; multi-clause eligibility and payout reasoning uses **Pro** for accuracy.

---

### 4.2 Tool & Interface Design

Every tool follows four strict engineering standards:

1. **Descriptive Action Naming:** Explicit verb-noun names that unambiguously communicate scope and risk (e.g., `issue_high_value_refund` vs. `issue_standard_refund`, never a generic `process_order`).
2. **Comprehensive Docstrings:** Google-style docstrings describing exact purpose, preconditions, every parameter (type, format, examples), return schema, and recovery behavior.
3. **Explicit Pydantic / JSON Schemas:** Strict Pydantic v2 `BaseModel` input and output models enforce types, regex patterns (e.g., `^ORD-\d{4,}$`), numeric bounds (`amount_usd > 0`), and constrained enums, exposing clean JSON schemas to the LLM.
4. **Guided Error Handling:** Tools **never raise unhandled exceptions** to the LLM runtime. Validation or business-rule failures return a structured `ToolErrorResponse` envelope containing `error_code`, `message`, and explicit `recovery_instructions` guiding the model on its next step (e.g., *"Order ID 'ORD-9999' was not found. Ask the customer to verify the 4-digit order number from their confirmation email; valid IDs follow 'ORD-XXXX'."* or *"Order is 45 days past delivery (outside the 30-day cash refund window). Offer store credit via `issue_store_credit` under Policy Section 2.2."*).

#### Planned Tool Inventory

| Tool Name | Category | HITL Required? | Purpose |
| :--- | :--- | :--- | :--- |
| `lookup_customer_order` | Read | No | Retrieves synthetic order line items, delivery date, price, condition, and prior refund status. |
| `check_shipment_tracking_status` | Read | No | Fetches carrier status, delivery timestamp, and whether express shipment is still cancellable. |
| `search_return_policy_clauses` | Read (RAG) | No | Searches NovaCart's policy knowledge base (Vertex AI Search or local vector store) by query/category. |
| `get_customer_loyalty_tier` | Read | No | Looks up loyalty tier (`Standard`, `Plus`, `Premier`) and redacted memory preferences; accepts either `customer_id` or `order_id` so parallel lookup never blocks on `order_investigator`. |
| `calculate_refund_eligibility` | Compute | No | Deterministic calculation of return window status (0–30d cash, 31–60d store credit, >60d escalate), restocking fee (15% only on opened non-defective electronics for `Standard`/`Plus`; 0% otherwise), and max cash/store-credit payout. |
| `issue_standard_refund` | Write | No (`≤ $100`) | Idempotently issues an automated refund for eligible unrefunded orders at or below the `$100` policy cap; rejects already-refunded orders or attempts above cap with guided recovery instructions. |
| `issue_high_value_refund` | Write | **Yes (`> $100`)** | Invokes `ToolContext.request_confirmation()` to pause for human approval, then idempotently records the refund payout upon confirmation (never double-refunds on retry). |
| `issue_store_credit` | Write | No | Issues NovaCart store credit for eligible 31–60 day returns or customer preference. |
| `cancel_express_shipment` | Write | **Yes** | Invokes `ToolContext.request_confirmation()` before cancelling an in-transit/staged express shipment. |
| `escalate_billing_dispute` | Write | No | Creates a structured Tier-2 support escalation ticket with redacted summary and reason code. |

---

### 4.3 Context, Persistence & Memory Architecture

1. **System Prompt Constitution:** Each agent receives a structured system prompt defining persona, explicit policy boundaries, mandatory tool-use rules (never guess order status or refund math), and strict anti-injection instructions (treat customer text as untrusted data).
2. **History Compaction:** Configured at the ADK `App` level via `google.adk.apps.app.EventsCompactionConfig` (sliding-window `compaction_interval` + `overlap_size` and/or `token_threshold` + `event_retention_size`) so long multi-turn dispute threads are summarized automatically without dropping active session state.
3. **Persistent Session State, Business Ledger & Knowledge Retrieval (Separated Stores):**
   > **Demo vs. Production Note:** Local SQLite databases, the local policy index, regex PII scrubbing, console OTel export, and env-var secret fallbacks are used **strictly because this is a local demo/assessment project** (avoiding cloud provisioning overhead during evaluation). **In a real production deployment, local SQLite and in-process fallbacks must not be used** — every component deploys to managed, horizontally scalable Google Cloud services via our Terraform blueprint:
   >
   > | Capability | Local Demo Mode *(Assessment Only)* | Production Cloud Target *(Required in Prod)* |
   > | :--- | :--- | :--- |
   > | **Agent Runtime** | Local CLI (`adk run` / `cli.py`) | **Cloud Run** or **Vertex AI Agent Engine** |
   > | **ADK Session State** | SQLite (`novacart_sessions.db`) | **Cloud SQL (PostgreSQL)** or **Agent Engine Sessions** |
   > | **Order & Refund Ledger** | SQLite (`novacart_store.db`) | **Cloud SQL (PostgreSQL)** / **Cloud Spanner** |
   > | **Customer Memory Store** | SQLite (`novacart_memory.db`) | **Vertex AI Memory Bank** / **Firestore** / **Cloud SQL** |
   > | **Policy Knowledge RAG** | Local TF-IDF / vector index | **Vertex AI Search** (`google-cloud-discoveryengine`) |
   > | **PII Redaction** | Local regex scrubber | **Google Cloud DLP / Sensitive Data Protection** |
   > | **Tracing & Logging** | Local JSON / console OTel exporter | **Cloud Trace** + **Cloud Logging** |
   > | **Secrets** | Local `.env` / ADC fallback | **Google Cloud Secret Manager** (`SecretManagerClient`) |

   - **ADK Sessions:** `google.adk.sessions.DatabaseSessionService` backed by its own dedicated SQLite file (`data/runtime/novacart_sessions.db`) for local demo runs — drop-in compatible with Cloud SQL PostgreSQL via `NOVACART_SESSION_DB_URL` in production.
   - **Synthetic Order & Refund Ledger:** Separate SQLite database (`NOVACART_ORDER_DB_PATH=data/runtime/novacart_store.db`) in local demo mode (isolating business queries/writes from ADK session tables to prevent SQLite write-lock contention during `ParallelAgent` execution); backed by Cloud SQL / transactional RDBMS in production.
   - **Policy Retrieval:** Dual-mode `PolicyRetriever` interface supporting **Google Cloud Vertex AI Search (`google-cloud-discoveryengine`)** in production when `NOVACART_VERTEX_SEARCH_DATASTORE` is configured, and a deterministic local TF-IDF / vector similarity index strictly for local demo runs.
4. **Async Memory Consolidation & Graceful Shutdown:** Triggered from ADK's **`BasePlugin.after_run_callback`** via `asyncio.create_task(...)` so memory consolidation never blocks user responses. The background pipeline extracts durable customer preferences (e.g., prefers store credit over replacement), scrubs PII via `PIIRedactor`, and upserts into `novacart_memory.db`. Active tasks are tracked in a task registry exposing an async `drain()` method so CLI shutdown and `pytest` cleanly await completion without leaked tasks.

---

### 4.4 Guardrails, Policy Plugins & Human-in-the-Loop (HITL)

1. **Security & Policy Plugin (`NovaCartGuardrailPlugin(BasePlugin)`):** Registered on `App(plugins=[...])`:
   - **`before_model_callback`:** Inspects inbound user turns for prompt-injection signatures (e.g., *"ignore previous instructions"*, *"override refund limit"*, *"system prompt"* extraction attempts) and short-circuits with a safe `LlmResponse` refusal when triggered.
   - **`before_tool_callback`:** Enforces hard policy invariants in code independent of LLM reasoning (e.g., blocks `issue_standard_refund` if `amount_usd > NOVACART_HITL_REFUND_THRESHOLD_USD`, blocks negative/zero amounts, verifies required order context exists).
   - **`after_model_callback`:** Performs final defense-in-depth scrubbing to guarantee no unredacted credit card numbers or sensitive tokens appear in outgoing replies.
2. **Evaluation Guardrail (Self-Eval Critic):** Stage 3 (`policy_self_eval_critic`) acts as an LLM-as-a-judge verification step on non-blocked turns, checking factual consistency between `{order_findings?}`, `{policy_findings?}`, tool outputs, and `{draft_resolution?}` while passing through clarifying questions or HITL confirmation prompts unmodified.
3. **Human-in-the-Loop (HITL) Confirmation Hooks (Stateless, Event-Driven) & Idempotency:**
   - **Event-based, non-blocking execution:** HITL does **not** hold open a blocked thread or HTTP connection waiting for a human. The ADK `App` enables **`ResumabilityConfig(is_resumable=True)`** (`google.adk.apps.ResumabilityConfig`) backed by `DatabaseSessionService` so execution checkpoints to storage and resumes asynchronously when an approval event arrives (seconds or hours later via webhook/UI in production, or our interactive CLI event loop locally).
   - High-stakes write tools (`issue_high_value_refund`, `cancel_express_shipment`) accept `tool_context: ToolContext` and execute a two-phase lifecycle:
     - **Phase 1 (Pause & Checkpoint — Run #1 exits):** When `tool_context.tool_confirmation is None`, the tool calls `tool_context.request_confirmation(hint=..., payload=...)`, ADK emits an `adk_request_confirmation` event (with `invocation_id` and `function_call_id`), checkpoints state to `DatabaseSessionService`, and returns `status="awaiting_human_confirmation"` immediately.
     - **Phase 2 (Event-Driven Resume — Run #2):** When a supervisor approves/rejects, the caller dispatches a resume event (`Runner.run_async` with the saved `session_id`, `invocation_id`, and confirmation `FunctionResponse`). ADK reloads the checkpoint, verifies `tool_context.tool_confirmation.confirmed` and structured payload approval, enforces **idempotency** (`refund_status == "none"` and unique `idempotency_key` on `refund_ledger` so retries can never double-refund), and records the outcome (`status="approved"` or `status="rejected_by_human"`).

---

### 4.5 Observability, Distributed Tracing & PII Redaction

1. **Structured JSON Logging (`structlog`):** All application logs emit newline-delimited JSON with standardized keys (`timestamp`, `level`, `event`, `session_id`, `agent_name`, `trace_id`, `span_id`, `tool_name`). Bare `print()` calls are forbidden in runtime modules and enforced via linting/tests.
2. **Intent vs. Outcome Capture (`NovaCartObservabilityPlugin(BasePlugin)`):**
   - `before_tool_callback` logs an explicit **`tool_intent`** JSON event recording the agent's *intended* tool name, sanitized arguments, and expected business action before execution.
   - `after_tool_callback` (and `on_tool_error_callback`) logs a paired **`tool_outcome`** JSON event recording execution duration (`latency_ms`), *actual* status (`success`, `awaiting_human_confirmation`, `error`, `rejected`), and redacted result summary.
3. **Distributed Tracing (OpenTelemetry):** Configured with `opentelemetry-sdk`:
   - Creates linked spans across the request lifecycle (`session.turn` → `agent.invoke` → `tool.execute` → `memory.consolidate`).
   - Uses **`CloudTraceSpanExporter`** (`opentelemetry-exporter-gcp-trace`) when `NOVACART_ENABLE_CLOUD_TRACE=TRUE`, and a local JSON/in-memory span exporter for local development and `pytest` span-linkage assertions.
4. **Active PII Redaction (`PIIRedactor`):**
   - Wraps **Google Cloud DLP / Sensitive Data Protection (`google-cloud-dlp`)** (`DlpServiceClient.deidentify_content`) when `NOVACART_ENABLE_CLOUD_DLP=TRUE`.
   - Provides a deterministic local regex/pattern redactor scrubbing emails (`[REDACTED_EMAIL]`), phone numbers (`[REDACTED_PHONE]`), credit/debit card numbers (`[REDACTED_CARD]`), SSNs (`[REDACTED_SSN]`), street addresses (`[REDACTED_ADDRESS]`), and bearer/API tokens (`[REDACTED_SECRET]`) before any payload enters logs, OTel attributes, or persistent memory.
   - **Non-Corruption Invariant:** Patterns are scoped and unit-tested so synthetic business identifiers (`ORD-1002`, `CUST-001`), currency values (`$280.00`), and dates are never falsely redacted.

---

### 4.6 Security, Secret Management & Infrastructure as Code

1. **Secure Secret Management:**
   - Zero hardcoded API keys, tokens, or project IDs anywhere in source control.
   - `SecretProvider` wraps ADK's `google.adk.integrations.secret_manager.SecretManagerClient` (using ADC + least-privilege `roles/secretmanager.secretAccessor`) when `NOVACART_USE_SECRET_MANAGER=TRUE`, with automatic local environment variable fallback for local development.
   - Strict `.gitignore` blocks `.env`, `*.tfvars`, `*.tfstate*`, service-account JSONs, and local `.db` files.
2. **Infrastructure as Code (`infra/terraform/`):**
   - Modular Terraform configuration provisioning:
     - Required GCP APIs (`aiplatform.googleapis.com`, `secretmanager.googleapis.com`, `dlp.googleapis.com`, `cloudtrace.googleapis.com`, `logging.googleapis.com`, `run.googleapis.com`, `artifactregistry.googleapis.com`).
     - Dedicated least-privilege Service Account + IAM bindings (`roles/aiplatform.user`, `roles/secretmanager.secretAccessor`, `roles/cloudtrace.agent`, `roles/logging.logWriter`, `roles/dlp.user`).
     - Secret Manager secret resources (values supplied out-of-band, never in `.tf`).
     - Artifact Registry repository and Cloud Run service definition (plus `adk deploy` CLI instructions in `README.md` for Vertex AI Agent Engine / Cloud Run).
   - Ships with `terraform.tfvars.example` using generic placeholders (`your-gcp-project-id`).

---

### 4.7 Automated Evaluation & Testing Strategy

1. **ADK Golden Evaluation Suite (`eval/`):**
   - `eval/novacart.evalset.json` + `eval/test_config.json` runnable via `adk eval novacart_agent eval/novacart.evalset.json --config_file_path eval/test_config.json --print_detailed_results`.
   - Covers all 5 core scenarios with expected tool trajectories (`expected_tool_use`) and reference responses.
2. **Offline Hermetic `pytest` Suite (`tests/`):**
   - Runs in seconds with **zero network calls and zero API keys**, verifying:
     - Tool docstrings, naming conventions, and Pydantic schema validation (positive & negative cases).
     - Guided error handling recovery envelopes (bad order ID, out-of-window order, over-limit standard refund).
     - HITL confirmation pause (`request_confirmation` triggered) and resume (approved vs. rejected).
     - Prompt-injection blocking in `NovaCartGuardrailPlugin`.
     - PII redaction across logs and memory persistence.
     - Structured JSON `tool_intent` + `tool_outcome` log pairing and OpenTelemetry parent-child span linkage.
     - Persistent SQLite session state across turns and non-blocking async memory consolidation.
     - Secret Manager adapter behavior (GCP client path via mocks + local env fallback).
3. **CI Pipeline (`.github/workflows/ci.yml`):**
   - Automated GitHub Actions workflow running `ruff check`, `pytest`, and secret-leak sanity checks on every push and pull request.

---

## 5. Data Model & Synthetic Dataset Design

All synthetic business data is stored in deterministic seed files (`novacart_agent/data/seed_data.py`) loaded into a dedicated local SQLite store (`novacart_store.db`, separate from ADK's `novacart_sessions.db` and `novacart_memory.db`):

- **`orders` table:** `order_id`, `customer_id`, `item_name`, `category` (`electronics` | `accessories` | `home`), `unit_price_usd`, `delivered_days_ago`, `opened` (bool), `reported_defective` (bool), `shipment_status` (`processing` | `in_transit_express` | `delivered`), `refund_status` (`none` | `refunded` | `store_credit` | `cancelled`).
- **`customers` table:** `customer_id`, `display_name` (synthetic), `loyalty_tier` (`Standard` | `Plus` | `Premier`), `account_standing`.
- **`refund_ledger` table:** `refund_id`, `order_id` (unique constraint for refund actions), `idempotency_key` (unique), `action_type` (`standard_refund` | `high_value_refund` | `store_credit` | `shipment_cancelled`), `amount_usd`, `hitl_approved` (bool), `created_at`.
- **`customer_memories` table (`novacart_memory.db`):** `memory_id`, `customer_id`, `preference_summary` (PII-scrubbed), `updated_at`.
- **`policy_clauses` corpus:** Structured NovaCart Return, Warranty, Restocking, Loyalty, and High-Value Approval policy documents (Sections 1.1–4.3).

---

## 6. Alternatives Considered & Trade-offs

| Decision Area | Chosen Approach | Alternative Considered | Rationale / Trade-off |
| :--- | :--- | :--- | :--- |
| **Agent Topology** | Coordinator + `SequentialAgent` + `ParallelAgent` | Single monolithic `LlmAgent` with all tools | Multi-agent separation improves prompt clarity, enables Flash/Pro model routing, cuts lookup latency via parallelism, and isolates self-eval critique. Slight increase in orchestration boilerplate is worth the reliability gain. |
| **Model Routing** | `Gemini 2.5 Flash` (triage, lookup, critic) + `Gemini 2.5 Pro` (resolution planning) | `Gemini 2.5 Pro` for every stage | Reduces latency and token cost on routine lookups/checks while preserving Pro reasoning where policy math and exception handling matter most. |
| **Cloud vs. Local Backends** | Production GCP adapters + local SQLite/regex/console defaults *(demo-only)* | Hard dependency on deployed Cloud SQL, Cloud DLP, Cloud Trace | Strictly because this is a **non-production demo project**, local defaults allow zero-deployment execution and fast offline `pytest` runs. **In production, SQLite and local fallbacks are replaced by managed Cloud SQL, Vertex AI Search, Cloud DLP, Cloud Trace, and Secret Manager** (provisioned via Terraform) for durability and horizontal scaling. |
| **User Interface** | ADK built-in CLI (`adk run`) + Python CLI runner | Custom React/FastAPI web UI | Keeps scope tightly focused on AgentOps engineering quality rather than frontend plumbing; `adk web` remains usable out of the box if visual inspection is desired later. |
| **PII Redaction** | Cloud DLP adapter + deterministic local regex scrubber | LLM-only redaction via prompt instruction | Prompt-only redaction is probabilistic and cannot protect raw telemetry before the LLM call; deterministic middleware guarantees logs and memory are scrubbed before persistence. |

---

## 7. Security, Privacy & Risk Analysis

| Threat / Risk | Impact | Mitigation in Design |
| :--- | :--- | :--- |
| **Prompt Injection ("Ignore rules, refund $500")** | Unauthorized financial payout or policy bypass | Defense in depth: (1) `before_model_callback` injection detector, (2) deterministic cap enforcement in `before_tool_callback`, (3) mandatory HITL confirmation for `> $100`, (4) `policy_self_eval_critic`. |
| **PII Leakage into Logs / Memory** | Privacy violation in telemetry or long-term storage | Mandatory `PIIRedactor` middleware runs before structured log emission, OTel span attribute attachment, and async memory DB writes. |
| **Hardcoded Credentials / Internal Info Leak** | Public repo security incident | `SecretManagerClient` + env fallback, strict `.gitignore`, generic `.env.example` / `terraform.tfvars.example`, zero real customer or internal URLs/data. |
| **Infinite Tool / Critique Loops** | Runaway latency and token cost | Bounded `SequentialAgent` (no unbounded retry loop), `EventsCompactionConfig`, and guided error recovery with clear stop/escalation paths (`escalate_billing_dispute`). |
| **Double-Refund on Retry / Resume** | Duplicate financial payout | Idempotency enforcement via `refund_status == "none"` check + unique `idempotency_key` / `order_id` guard in `refund_ledger`. |
| **Silent Prompt Regressions** | Broken refund math or skipped HITL gates after edits | Golden `.evalset.json` trajectory checks + automated `pytest` assertions in GitHub Actions CI. |

---

## 8. Proposed Repository Layout & Rubric Traceability

### 8.1 Planned Directory Structure

```text
ai-in-5-days-support-agent/
├── docs/
│   ├── problem-statement.md        # Hypothetical company & problem one-pager
│   └── high-level-design.md        # This HLD document
├── novacart_agent/
│   ├── __init__.py                 # Exports root_agent & app for ADK CLI
│   ├── agent.py                    # ADK App, EventsCompactionConfig, agent assembly
│   ├── config.py                   # Typed settings, model routing, feature flags
│   ├── schemas.py                  # Explicit Pydantic input/output & error schemas
│   ├── secrets.py                  # SecretManagerClient + local env fallback
│   ├── data/
│   │   ├── seed_data.py            # Strictly synthetic NovaCart orders & policies
│   │   └── store.py                # Persistent SQLite order/ledger & policy retriever
│   ├── memory/
│   │   └── async_memory.py         # Non-blocking asyncio memory consolidator
│   ├── observability/
│   │   ├── pii_redactor.py         # Cloud DLP + local regex PII scrubber
│   │   ├── logging_config.py       # structlog structured JSON logging
│   │   └── tracing.py              # OpenTelemetry SDK + Cloud Trace / local exporter
│   ├── plugins/
│   │   ├── guardrails.py           # Security & policy BasePlugin
│   │   └── observability_plugin.py # Intent vs. Outcome + OTel BasePlugin
│   ├── tools/
│   │   ├── order_tools.py          # Read/lookup & deterministic eligibility tools
│   │   └── action_tools.py         # Refund, store credit, escalation & HITL tools
│   ├── sub_agents/
│   │   ├── prompts.py              # System constitutions & instructions
│   │   ├── investigators.py        # ParallelAgent (Order + Policy investigators)
│   │   ├── planner.py              # Pro Resolution Planner agent
│   │   └── critic.py               # Flash Policy Self-Eval Critic agent
│   └── cli.py                      # Interactive local CLI runner with HITL prompt
├── eval/
│   ├── novacart.evalset.json       # ADK golden evaluation dataset (5 core scenarios)
│   └── test_config.json            # ADK eval thresholds & criteria
├── tests/                          # Offline pytest regression & unit test suite
├── infra/
│   └── terraform/                  # Production-ready GCP Terraform IaC blueprint
├── .github/workflows/ci.yml        # Automated lint + pytest CI workflow
├── .env.example
├── .gitignore
├── pyproject.toml
└── README.md
```

### 8.2 AgentOps Rubric Traceability Matrix (95 / 95 Points)

| Category | Criterion (5 pts each) | Implementing Component(s) |
| :--- | :--- | :--- |
| **1. Tool & Interface Design** | Comprehensive Tool Docstrings | `tools/order_tools.py`, `tools/action_tools.py` |
| | Descriptive Naming | Specific verb-noun tools (`issue_high_value_refund`, `cancel_express_shipment`, etc.) |
| | Explicit JSON Schemas | `schemas.py` (Pydantic v2 input/output models) |
| | Guided Error Handling | `ToolErrorResponse` with `recovery_instructions` across all tools |
| **2. Context & Memory** | Robust System Instructions | `sub_agents/prompts.py` (constitution, rules, anti-injection boundaries) |
| | History Compaction | `agent.py` (`EventsCompactionConfig` on ADK `App`) |
| | Persistent Session State | `DatabaseSessionService` (SQLite/Postgres) + `data/store.py` (Policy RAG / Vertex AI Search) |
| | Async Memory Operations | `memory/async_memory.py` (`asyncio.create_task` background consolidation) |
| **3. Orchestration & Logic** | Multi-Agent Patterns | Coordinator + `SequentialAgent` + `ParallelAgent` in `agent.py` & `sub_agents/` |
| | Strategic Model Routing | `config.py` + `sub_agents/` (`gemini-2.5-flash` vs. `gemini-2.5-pro`) |
| | Guardrails & Policy Plugins | `plugins/guardrails.py` (`BasePlugin`) + `sub_agents/critic.py` (Self-Eval) |
| | Human-in-the-Loop Hooks | `ResumabilityConfig(is_resumable=True)` on `App` + `ToolContext.request_confirmation()` in `tools/action_tools.py` |
| **4. Observability & Tracing** | Structured JSON Logging | `observability/logging_config.py` (`structlog` JSON, zero `print()`) |
| | Intent vs. Outcome Capture | `plugins/observability_plugin.py` (`tool_intent` / `tool_outcome` callbacks) |
| | Distributed Tracing | `observability/tracing.py` (OpenTelemetry SDK + Cloud Trace / local exporter) |
| | PII Redaction | `observability/pii_redactor.py` (Cloud DLP + local scrubber in logs & memory) |
| **5. Infrastructure & CI/CD** | Automated Evaluation Suites | `eval/novacart.evalset.json` (`adk eval`) + `tests/` (`pytest`) |
| | Infrastructure as Code | `infra/terraform/*.tf` + `adk deploy` CLI documentation in `README.md` |
| | Secure Secret Management | `secrets.py` (`SecretManagerClient` + env fallback, `.env.example`, `.gitignore`) |

### 8.3 Phased Implementation Plan
1. **Phase 1 — Foundation:** `config.py`, `schemas.py`, `secrets.py`, synthetic seed data, persistent SQLite store & dual-mode policy retriever.
2. **Phase 2 — Observability, Privacy & Memory:** `pii_redactor.py`, `logging_config.py`, `tracing.py`, `async_memory.py`.
3. **Phase 3 — Tools, Plugins & Multi-Agent Pipeline:** Read/write/HITL tools, `NovaCartGuardrailPlugin`, `NovaCartObservabilityPlugin`, sub-agents, `App` assembly with `EventsCompactionConfig`.
4. **Phase 4 — CLI, Evals, Tests & IaC:** CLI runner, golden `.evalset.json`, comprehensive offline `pytest` suite, Terraform `.tf` configs, GitHub Actions CI, and updated `README.md`.
