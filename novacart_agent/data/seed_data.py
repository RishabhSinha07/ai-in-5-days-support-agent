"""Strictly synthetic NovaCart customer, order, and policy seed data.

HYPOTHETICAL DEMO DATA ONLY: All customers, orders, tracking numbers, and
policy clauses below are fictional and created for automated testing and demos.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SeedCustomer:
    customer_id: str
    display_name: str
    loyalty_tier: str
    account_standing: str


@dataclass(frozen=True)
class SeedOrder:
    order_id: str
    customer_id: str
    item_name: str
    category: str
    unit_price_usd: float
    delivered_days_ago: int | None
    opened: bool
    reported_defective: bool
    shipment_status: str
    carrier: str
    tracking_number: str
    refund_status: str = "none"


@dataclass(frozen=True)
class PolicyClause:
    section_id: str
    title: str
    content: str
    tags: tuple[str, ...]


SEED_CUSTOMERS: tuple[SeedCustomer, ...] = (
    SeedCustomer("CUST-101", "Alex Rivera", "Standard", "good"),
    SeedCustomer("CUST-102", "Jordan Patel", "Plus", "good"),
    SeedCustomer("CUST-103", "Morgan Chen", "Premier", "good"),
    SeedCustomer("CUST-104", "Taylor Brooks", "Standard", "good"),
    SeedCustomer("CUST-105", "Casey Nguyen", "Plus", "good"),
)

SEED_ORDERS: tuple[SeedOrder, ...] = (
    # Scenario 1: Low-value defective accessory within 30d -> Auto-approved $45 refund
    SeedOrder(
        order_id="ORD-1001",
        customer_id="CUST-101",
        item_name="NovaLink 7-in-1 USB-C Hub",
        category="accessories",
        unit_price_usd=45.00,
        delivered_days_ago=6,
        opened=True,
        reported_defective=True,
        shipment_status="delivered",
        carrier="NovaExpress",
        tracking_number="NVX-9001001",
    ),
    # Scenario 2: High-value defective electronics within 30d -> HITL required ($280 > $100)
    SeedOrder(
        order_id="ORD-1002",
        customer_id="CUST-102",
        item_name="AeroQuiet Pro Noise-Canceling Headphones",
        category="electronics",
        unit_price_usd=280.00,
        delivered_days_ago=10,
        opened=True,
        reported_defective=True,
        shipment_status="delivered",
        carrier="NovaExpress",
        tracking_number="NVX-9001002",
    ),
    # Scenario 3: 45-day-old order (31-60d window) -> Store credit only ($85)
    SeedOrder(
        order_id="ORD-1003",
        customer_id="CUST-104",
        item_name="LumiDesk Smart LED Lamp",
        category="home",
        unit_price_usd=85.00,
        delivered_days_ago=45,
        opened=True,
        reported_defective=False,
        shipment_status="delivered",
        carrier="SwiftParcel",
        tracking_number="SWP-9001003",
    ),
    # Edge Case A: Opened, non-defective electronics for Standard tier -> 15% restocking fee ($119)
    SeedOrder(
        order_id="ORD-1004",
        customer_id="CUST-101",
        item_name="PulseMech Wireless Keyboard",
        category="electronics",
        unit_price_usd=140.00,
        delivered_days_ago=12,
        opened=True,
        reported_defective=False,
        shipment_status="delivered",
        carrier="NovaExpress",
        tracking_number="NVX-9001004",
    ),
    # Edge Case B: Opened, non-defective electronics for Premier tier -> 0% fee waived ($240 HITL)
    SeedOrder(
        order_id="ORD-1005",
        customer_id="CUST-103",
        item_name="ThermoSense Smart Thermostat",
        category="electronics",
        unit_price_usd=240.00,
        delivered_days_ago=8,
        opened=True,
        reported_defective=False,
        shipment_status="delivered",
        carrier="NovaExpress",
        tracking_number="NVX-9001005",
    ),
    # Edge Case C: In-transit express shipment -> HITL required to cancel express shipment
    SeedOrder(
        order_id="ORD-1006",
        customer_id="CUST-105",
        item_name="CleanBot S4 Robotic Vacuum",
        category="home",
        unit_price_usd=320.00,
        delivered_days_ago=None,
        opened=False,
        reported_defective=False,
        shipment_status="in_transit_express",
        carrier="NovaExpress Air",
        tracking_number="NVX-9001006",
    ),
    # Edge Case D: Already refunded -> Idempotency blocks duplicate refund
    SeedOrder(
        order_id="ORD-1007",
        customer_id="CUST-101",
        item_name="MagCharge 3-in-1 Pad",
        category="accessories",
        unit_price_usd=65.00,
        delivered_days_ago=14,
        opened=True,
        reported_defective=True,
        shipment_status="delivered",
        carrier="SwiftParcel",
        tracking_number="SWP-9001007",
        refund_status="refunded",
    ),
    # Edge Case E: Over 60 days old (75 days) -> Escalation required
    SeedOrder(
        order_id="ORD-1008",
        customer_id="CUST-104",
        item_name="SoundBar Mini",
        category="electronics",
        unit_price_usd=199.00,
        delivered_days_ago=75,
        opened=True,
        reported_defective=False,
        shipment_status="delivered",
        carrier="SwiftParcel",
        tracking_number="SWP-9001008",
    ),
)

POLICY_CLAUSES: tuple[PolicyClause, ...] = (
    PolicyClause(
        section_id="1.1",
        title="Standard 30-Day Cash Refund Window",
        content=(
            "Orders delivered within 30 calendar days are eligible for a cash refund to the "
            "original payment method, subject to applicable restocking fee rules and supervisor "
            "approval thresholds."
        ),
        tags=("refund", "30 days", "cash", "return window", "eligibility"),
    ),
    PolicyClause(
        section_id="1.2",
        title="Extended 31 to 60 Day Store Credit Window",
        content=(
            "Orders delivered between 31 and 60 calendar days ago are no longer eligible for a "
            "cash refund. Customers may receive NovaCart store credit instead, regardless of "
            "loyalty tier, via issue_store_credit."
        ),
        tags=("store credit", "31", "60 days", "late return", "extended window"),
    ),
    PolicyClause(
        section_id="1.3",
        title="Returns Beyond 60 Days Post-Delivery",
        content=(
            "Orders delivered more than 60 calendar days ago are ineligible for automated refunds "
            "or store credit. Support must create a Tier-2 escalation ticket via "
            "escalate_billing_dispute."
        ),
        tags=("60 days", "expired", "escalation", "ineligible", "tier 2"),
    ),
    PolicyClause(
        section_id="2.1",
        title="Opened Electronics 15% Restocking Fee",
        content=(
            "A 15% restocking fee applies strictly to opened, non-defective electronics returned "
            "by Standard or Plus tier customers. Unopened electronics and non-electronics "
            "(accessories, home goods) incur 0% restocking fee."
        ),
        tags=("restocking", "15%", "opened", "electronics", "fee", "unopened"),
    ),
    PolicyClause(
        section_id="2.2",
        title="Restocking Fee Waivers (Defective Items & Premier Tier)",
        content=(
            "The 15% restocking fee is automatically waived (0% fee) if the item arrived damaged "
            "or defective, or if the customer holds NovaCart Premier loyalty status."
        ),
        tags=("waiver", "defective", "damaged", "premier", "loyalty", "restocking"),
    ),
    PolicyClause(
        section_id="3.1",
        title="Autonomous vs. Supervisor-Approved Refund Thresholds",
        content=(
            "Eligible cash refunds of $100.00 or less may be executed automatically via "
            "issue_standard_refund. Any cash refund strictly exceeding $100.00 requires explicit "
            "human supervisor confirmation via issue_high_value_refund before payout."
        ),
        tags=("threshold", "100", "supervisor", "approval", "hitl", "high value", "refund"),
    ),
    PolicyClause(
        section_id="3.2",
        title="Express Shipment Cancellation Control",
        content=(
            "Express shipments currently in transit (in_transit_express) cannot be cancelled "
            "autonomously due to carrier intercept fees and require explicit human confirmation "
            "via cancel_express_shipment."
        ),
        tags=("cancel", "shipment", "express", "in transit", "hitl", "carrier"),
    ),
    PolicyClause(
        section_id="4.1",
        title="Duplicate Payout Prevention & Idempotency",
        content=(
            "An order that has already been refunded, credited, or cancelled cannot be refunded "
            "a second time. Duplicate requests must be rejected idempotently and escalated if "
            "the customer disputes the prior transaction."
        ),
        tags=("duplicate", "idempotency", "already refunded", "dispute"),
    ),
    PolicyClause(
        section_id="4.2",
        title="Customer Privacy & PII Handling",
        content=(
            "NovaCart support agents never store or log raw customer emails, phone numbers, "
            "payment card numbers, SSNs, or street addresses in telemetry or persistent memory."
        ),
        tags=("pii", "privacy", "redaction", "card", "email", "security"),
    ),
)
