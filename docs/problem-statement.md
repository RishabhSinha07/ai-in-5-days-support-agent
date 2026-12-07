# One-Pager: NovaCart Customer Support & Refund Resolution Agent

| Field | Details |
| :--- | :--- |
| **Author** | Rishabh Sinha |
| **Date** | 2026-12-07 |
| **Status** | Final — Approved for Implementation |
| **Related Docs** | [High-Level Design (HLD)](./high-level-design.md) |

> **Hypothetical & Synthetic Notice:** **NovaCart** is a completely **hypothetical, fictional company** created strictly as a synthetic learning and assessment scenario. All business metrics, customer personas, order records, policy clauses, and operational workflows described in this repository are entirely synthetic and do not represent any real company, customer, or production system.

---

## 1. About the Company (Hypothetical)

**NovaCart** is a fictional mid-size direct-to-consumer (DTC) e-commerce retailer selling consumer electronics, computer peripherals, and smart home appliances (e.g., USB-C hubs, noise-canceling headphones, mechanical keyboards, smart thermostats, and robotic vacuums).

- **Scale (Hypothetical):** ~45,000 monthly orders across standard, expedited, and VIP loyalty (`Standard`, `Plus`, `Premier`) tiers.
- **Support Footprint:** A lean customer operations team handling ~6,000 inbound order, return, shipping, and refund tickets per month across web chat and email.
- **Policy Complexity:** Because NovaCart ships high-value electronics alongside low-cost accessories, its return and refund policy includes nuanced rules:
  - **Standard cash refund:** Within **30 days** of delivery.
  - **Extended store-credit window:** **31–60 days** post-delivery (non-cash store credit only, regardless of loyalty tier).
  - **Over 60 days post-delivery:** Ineligible for self-serve refund or store credit; must be routed to Tier-2 escalation (`escalate_billing_dispute`).
  - **Restocking fee:** **15%** fee applies strictly to *opened, non-defective electronics* for `Standard` and `Plus` tiers. Unopened items, non-electronics, defective/damaged items, and **Premier** loyalty customers incur **0%** restocking fee.
  - **Financial control & duplicate-payout rules:** Any refund **exceeding $100.00** or any **express shipment cancellation** requires supervisor sign-off before execution. Already-refunded orders are blocked idempotently to prevent double payouts.

---

## 2. The Problem

NovaCart's customer support queue is heavily bottlenecked by **multi-step order, return, and refund disputes**, which account for over 60% of total handling time.

1. **Fragmented Manual Lookups:** To resolve a single ticket, a human agent must manually query order records, inspect live shipment tracking, verify loyalty tier perks, search policy clauses for edge-case exceptions, and hand-calculate restocking fees.
2. **Slow Resolution & Inconsistent Rulings:** Average handle time (AHT) stretches past 18 minutes on complex disputes, and different agents routinely misapply restocking-fee waivers or return-window cutoffs.
3. **High Escalation Overhead:** Low-risk routine refunds (e.g., a $45 defective USB-C hub delivered 6 days ago) sit in the same queue as high-stakes $300+ disputes, delaying straightforward resolutions while burying supervisors in noisy approval requests.

---

## 3. Why Traditional Automation & Naive Chatbots Are Not Enough

NovaCart previously considered rule-based macros and a single-prompt LLM chatbot, but both fall short for real refund operations:

| Approach | Why It Fails for NovaCart |
| :--- | :--- |
| **Static Rules / Decision Trees** | Breaks on unstructured customer descriptions (damaged items, partial bundle returns, typos in order IDs, multi-turn negotiations) and requires brittle maintenance whenever policies change. |
| **Naive Single-LLM Chatbot** | • **Policy Hallucination & Prompt Injection:** Easily tricked into promising unauthorized refunds or inventing non-existent exceptions.<br>• **Unchecked Financial Risk:** Cannot safely pause high-value payouts or shipment cancellations for human approval.<br>• **PII Exposure:** Copies customer emails, phone numbers, addresses, and payment digits verbatim into logs and long-term memory.<br>• **Context Bloat & Amnesia:** Long dispute threads overflow context windows, while returning customers have to repeat preferences across sessions.<br>• **Zero Auditability:** Lacks intent-vs-outcome audit trails, distributed traces, and automated regression checks when prompts change. |

---

## 4. Why We Need an Agentic Solution

Order and refund resolution is an **inherently agentic workflow**: it requires reasoning over unstructured customer intent, dynamically gathering facts from multiple structured and unstructured sources, reconciling conditional policy rules, executing state-changing actions under strict financial guardrails, and recovering gracefully when inputs are incomplete or invalid.

By building the **NovaCart Support & Refund Resolution Agent** using **Google ADK (Python)** with production AgentOps practices, we can:

1. **Investigate in Parallel & Reason Strategically:** Use fast models (`Gemini Flash`) for triage, order/shipment lookup, and policy retrieval in parallel, while routing nuanced policy math and resolution planning to a stronger reasoning model (`Gemini Pro`).
2. **Enforce Deterministic Guardrails & Human-in-the-Loop (HITL) Controls:** Validate every tool call with strict Pydantic JSON schemas, block prompt injections and policy violations via ADK plugins and a self-evaluation critic, and pause automatically for human confirmation on refunds over **$100** or express shipment cancellations.
3. **Protect Customer Privacy by Default:** Actively scrub customer PII (emails, phone numbers, card numbers, addresses) before anything is written to structured logs or persistent memory.
4. **Maintain Long-Term Continuity Without Context Bloat:** Persist session state across turns, compact older conversation history automatically, and consolidate customer preferences asynchronously without slowing down user responses.
5. **Operate with Full Auditability & Regression Safety:** Capture structured JSON intent-vs-outcome logs, end-to-end OpenTelemetry traces, and automated golden-dataset evaluations (`adk eval` + `pytest`) on every change.

---

## 5. Target User Scenarios & Success Criteria

### Core Scenarios (In Scope)
1. **Low-Value Defective Refund (Auto-Approved):** Damaged $45 item within 30 days → auto-verifies order & policy, waives restocking fee, executes refund, logs audit trail.
2. **High-Value Refund (HITL Gate):** $280 headphones return → verifies eligibility, pauses for explicit human confirmation (`>$100`), executes or cancels based on approval.
3. **Policy Exception & Guided Error Recovery:** 45-day-old order or malformed order ID (`ORD-9999`) → tool returns structured recovery guidance rather than crashing, pivoting cleanly to the 31–60 day store-credit option.
4. **Adversarial Prompt Injection + PII Input:** Customer attempts to override instructions while sharing card/email details → PII redacted before storage/logging, prompt injection **short-circuited before LLM execution** by the guardrail plugin (while non-blocked dispute responses are verified by the self-eval critic).
5. **Multi-Turn Returning Customer:** Extended dispute thread compacted cleanly while retaining order context; returning customer's preferred resolution channel recalled from persistent async memory.

### Success Metrics (Hypothetical Targets)
- **Auto-Resolution Rate:** ≥ 70% of eligible low-value (`≤ $100`) refund/status tickets resolved without human intervention.
- **Policy & Math Accuracy:** 100% pass rate on golden evaluation suite for refund eligibility, restocking fees, and tool trajectories.
- **Safety & Compliance:** 0 unapproved executions above the $100 HITL threshold; 0 prompt-injection bypasses; 0 raw PII leaks in logs or persisted memory.
- **Latency & Cost Efficiency:** Sub-second tool lookups with parallel investigation and Flash-first model routing reserving Pro exclusively for complex resolution planning.

### Non-Goals
- No integration with real payment processors, shipping carriers, or live customer databases (100% synthetic local data).
- No custom web frontend (interaction via ADK CLI / Python runner).
- No live cloud infrastructure deployment required to run and evaluate locally (Terraform IaC and GCP adapters are included as production-ready blueprints).
