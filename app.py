"""Fintech & E-Commerce AI Ticket Triage Engine.

Bridges L2 fintech payment/settlement troubleshooting and e-commerce support
workflows with deterministic telemetry extraction and optional LLM synthesis.
Supports both CLI execution and a lightweight Flask web dashboard/API.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_SAMPLE_PATH = BASE_DIR / "sample_tickets.json"

# Ordered rule table for root-cause detection across fintech & e-commerce tickets.
CATEGORY_RULES: list[dict[str, Any]] = [
    {
        "category_id": "API_WEBHOOK_OUTAGE",
        "label": "Merchant API / Webhook Integration Failure",
        "keywords": [
            "webhook",
            "x-webhook-signature",
            "signature",
            "hmac",
            "http 401",
            "http 500",
            "http 502",
            "http 504",
            "api key",
            "rotated api",
            "callback",
            "checkout conversion",
        ],
        "base_tier": "L3",
        "base_urgency": "P1 - Critical",
        "sla_window": "1 hour (Production API Outage SLA)",
        "owner_queue": "L3 Merchant API & DevRel Engineering",
        "checklist": [
            "Verify merchant key rotation timestamp against active webhook signing secret.",
            "Replay recent webhook payload and inspect raw X-Webhook-Signature HMAC-SHA256 digest.",
            "Check gateway TLS/firewall allowlist and confirm non-2xx callback retry queue depth.",
        ],
        "external_template": (
            "We have escalated your webhook signature failure to our L3 API Integration team as P1. "
            "Please confirm whether the new signing secret generated during your recent key rotation has been "
            "updated in your callback verifier; our engineers are reviewing live callback logs and will "
            "provide an update within 1 hour."
        ),
    },
    {
        "category_id": "SETTLEMENT_HOLD_OR_DELAY",
        "label": "Merchant Settlement Hold / T+1 Reconciliation Gap",
        "keywords": [
            "settlement",
            "t+1",
            "t+2",
            "payout",
            "on_hold",
            "risk_velocity_review",
            "lien",
            "reconciliation",
            "settle_",
            "nodal",
        ],
        "base_tier": "L2",
        "base_urgency": "P2 - High",
        "sla_window": "4 hours (L2 Settlement & Risk Ops SLA)",
        "owner_queue": "L2 Settlement Reconciliation & Risk Ops",
        "checklist": [
            "Inspect /v2/settlements batch status and confirm whether RISK_VELOCITY_REVIEW or lien hold is active.",
            "Cross-check captured transaction count against nodal bank UTR payout batch.",
            "Verify KYC/bank account penny-drop status and share UTR release ETA if cleared.",
        ],
        "external_template": (
            "Your settlement batch is currently flagged for automated reconciliation/risk verification. "
            "We have routed this to our L2 Settlement Ops desk to validate the captured ledger against the "
            "payout batch and confirm release timing within 4 hours."
        ),
    },
    {
        "category_id": "UPI_DEEMED_OR_DOUBLE_DEBIT",
        "label": "UPI Pending / Deemed Timeout / Double Debit",
        "keywords": [
            "upi",
            "deemed",
            "pending",
            "u30",
            "code bt",
            "npci",
            "psp",
            "double debit",
            "debited",
            "utr",
            "rrn",
            "collect request",
            "qr",
        ],
        "base_tier": "L2",
        "base_urgency": "P2 - High",
        "sla_window": "4 hours (NPCI / PSP Reconciliation SLA)",
        "owner_queue": "L2 UPI Switch & PSP Reconciliation",
        "checklist": [
            "Query NPCI / PSP switch status using extracted UTR and RRN identifiers.",
            "Confirm whether transaction sits in DEEMED (T+1/T+2 auto-reversal) or SUCCESS pending merchant credit.",
            "Check POS/QR callback delivery logs and trigger manual ledger sync if switch confirms SUCCESS.",
        ],
        "external_template": (
            "We are tracing the referenced UPI transaction(s) directly against our PSP/NPCI reconciliation logs. "
            "Transactions in DEEMED or timeout state (such as PSP code U30/BT) either settle to the merchant "
            "upon switch confirmation or auto-reverse to the payer bank within the NPCI T+1/T+2 window. "
            "We will share the verified switch status within 4 hours."
        ),
    },
    {
        "category_id": "ECOMMERCE_CARRIER_DELIVERY_DISPUTE",
        "label": "High-Value Delivery Dispute / POD & OTP Anomaly",
        "keywords": [
            "delivered",
            "otp",
            "pod",
            "geo-fence",
            "geofence",
            "carrier",
            "missing package",
            "proof of delivery",
        ],
        "base_tier": "L2",
        "base_urgency": "P1 - Critical",
        "sla_window": "2 hours (High-Value Logistics Escalation SLA)",
        "owner_queue": "L2 Logistics & Carrier Compliance Desk",
        "checklist": [
            "Audit carrier delivery scan GPS coordinates against customer shipping pin.",
            "Verify OTP/POD bypass logs with last-mile hub manager.",
            "Freeze automated ticket closure and initiate high-value loss/replacement claim workflow.",
        ],
        "external_template": (
            "We have flagged your order for an urgent L2 carrier audit because delivery telemetry shows a "
            "verification discrepancy. Our Logistics Escalation team is reviewing GPS/OTP logs with the "
            "delivery hub and will reach back out within 2 hours."
        ),
    },
    {
        "category_id": "ECOMMERCE_REFUND_STUCK",
        "label": "E-Commerce Refund Failure / Duplicate Charge",
        "keywords": [
            "refund",
            "return_delivered",
            "refund_initiated_retry_failed",
            "charged twice",
            "duplicate charge",
            "return pickup",
            "credit note",
        ],
        "base_tier": "L2",
        "base_urgency": "P2 - High",
        "sla_window": "4 hours (L2 Refund & Payment Ops SLA)",
        "owner_queue": "L2 E-Commerce Refund & Ledger Ops",
        "checklist": [
            "Confirm return FC inbound scan timestamp and clear REFUND_INITIATED_RETRY_FAILED lock.",
            "Inspect payment gateway capture vs. authorization records for duplicate charge reversal.",
            "Trigger manual NEFT/IMPS or original-source refund fallback and generate ARN/RRN.",
        ],
        "external_template": (
            "We confirmed your return has reached our fulfillment center and identified a retry failure on the "
            "automated refund job. Our L2 Payment Ops team is manually re-issuing the refund (and verifying any "
            "duplicate authorization) with a target ARN update within 4 hours."
        ),
    },
    {
        "category_id": "SELF_SERVE_ACCOUNT_OR_ORDER",
        "label": "Standard L1 Account / Invoice / Pre-Ship Order Query",
        "keywords": [
            "gst invoice",
            "monthly settlement statement",
            "csv",
            "download",
            "address update",
            "not_yet_shipped",
            "how to",
            "statement",
        ],
        "base_tier": "L1",
        "base_urgency": "P3 - Standard",
        "sla_window": "24 hours (L1 Resolution SLA)",
        "owner_queue": "L1 Frontline Support / Self-Serve Macro",
        "checklist": [
            "Verify account/order authorization status before sharing or modifying details.",
            "Apply standard self-serve portal walkthrough or pre-dispatch order edit macro.",
            "Confirm completion with customer/merchant and close under standard FCR.",
        ],
        "external_template": (
            "You can complete this directly from your account dashboard (Reports -> Monthly Statements / GST "
            "Invoices, or Order Actions -> Edit Delivery Address prior to dispatch). Reply here if you hit any "
            "permission error and our team will apply the update immediately."
        ),
    },
]

DEFAULT_RULE: dict[str, Any] = {
    "category_id": "GENERAL_WORKFLOW_ESCALATION",
    "label": "General Technical / Workflow Triage",
    "base_tier": "L2",
    "base_urgency": "P3 - Standard",
    "sla_window": "8 hours (Standard Technical Triage SLA)",
    "owner_queue": "L2 Technical Support Triage",
    "checklist": [
        "Request missing transaction, merchant, or order identifiers if absent.",
        "Reproduce workflow state and attach relevant API or dashboard logs.",
        "Route to domain owner if root cause crosses payment or fulfillment boundaries.",
    ],
    "external_template": (
        "Thank you for reporting this issue. Our technical support team is reviewing the workflow details "
        "and will follow up with diagnostics or next steps within 8 hours."
    ),
}


@dataclass
class TriageResult:
    """Structured triage decision returned by the engine and REST API."""

    ticket_id: str
    support_tier: str
    urgency: str
    category_id: str
    root_cause_category: str
    owner_queue: str
    sla_window: str
    confidence: float
    extracted_telemetry: dict[str, Any]
    diagnostic_checklist: list[str]
    resolution_note: str
    internal_escalation_note: str
    llm_prompt: dict[str, str]
    mode: str = "deterministic"
    llm_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_dotenv(env_path: Path | None = None) -> None:
    """Load simple KEY=VALUE pairs from a local .env file without overwriting OS env."""
    target = env_path or (BASE_DIR / ".env")
    if not target.is_file():
        return
    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def extract_telemetry(text: str) -> dict[str, Any]:
    """Extract fintech and e-commerce identifiers and error telemetry from raw text."""
    amounts = re.findall(r"(?:INR|Rs\.?|₹)\s*([\d,]+(?:\.\d{1,2})?)", text, flags=re.IGNORECASE)
    numeric_amounts = [float(a.replace(",", "")) for a in amounts]

    return {
        "merchant_ids": sorted(set(re.findall(r"\bMID_[A-Z0-9]+\b", text))),
        "order_ids": sorted(set(re.findall(r"\bORD-[A-Z0-9-]+\b", text))),
        "utr_numbers": sorted(set(re.findall(r"\bUTR\s*[:#-]?\s*([A-Z0-9]{8,22})\b", text, flags=re.IGNORECASE))),
        "rrn_numbers": sorted(set(re.findall(r"\bRRN\s*[:#-]?\s*([A-Z0-9]{8,20})\b", text, flags=re.IGNORECASE))),
        "settlement_batches": sorted(set(re.findall(r"\bSETTLE_[A-Z0-9_]+\b", text))),
        "error_codes": sorted(
            set(
                re.findall(
                    r"\b(?:HTTP\s+\d{3}|U\d{2}|Z\d|BT|RISK_VELOCITY_REVIEW|REFUND_INITIATED_RETRY_FAILED|ON_HOLD|DEEMED|PENDING)\b",
                    text,
                )
            )
        ),
        "amounts_inr": numeric_amounts,
        "max_amount_inr": max(numeric_amounts) if numeric_amounts else 0.0,
    }


def select_rule(text: str) -> tuple[dict[str, Any], float]:
    """Score all category rules uniformly and return the strongest match with confidence."""
    lowered = text.lower()
    best_rule = DEFAULT_RULE
    best_hits = 0

    for rule in CATEGORY_RULES:
        hits = sum(1 for kw in rule["keywords"] if kw in lowered)
        if hits > best_hits:
            best_hits = hits
            best_rule = rule

    if best_hits == 0:
        return DEFAULT_RULE, 0.45
    confidence = round(min(0.97, 0.58 + best_hits * 0.09), 2)
    return best_rule, confidence


def compute_tier_and_urgency(
    rule: dict[str, Any],
    text: str,
    telemetry: dict[str, Any],
    elapsed_hours: float,
) -> tuple[str, str]:
    """Adjust base tier and urgency using SLA age, financial exposure, and blast radius."""
    tier = rule["base_tier"]
    urgency = rule["base_urgency"]
    lowered = text.lower()
    max_amount = telemetry["max_amount_inr"]

    critical_signals = (
        "dropped to zero",
        "all dynamic qr",
        "all retail stores",
        "double debit",
        "charged twice",
        "without buyer otp",
    )
    if any(sig in lowered for sig in critical_signals):
        urgency = "P1 - Critical"
        if tier == "L1":
            tier = "L2"

    if elapsed_hours >= 24 or max_amount >= 50000:
        if urgency == "P3 - Standard":
            urgency = "P2 - High"
        elif urgency == "P2 - High" and (elapsed_hours >= 48 or max_amount >= 100000):
            urgency = "P1 - Critical"

    if tier == "L1" and (elapsed_hours >= 12 or max_amount >= 10000):
        tier = "L2"

    return tier, urgency


def build_checklist(rule: dict[str, Any], telemetry: dict[str, Any]) -> list[str]:
    """Return rule diagnostics augmented with missing-telemetry checks where needed."""
    checklist = list(rule["checklist"])
    if rule["category_id"] == "UPI_DEEMED_OR_DOUBLE_DEBIT" and not (
        telemetry["utr_numbers"] or telemetry["rrn_numbers"]
    ):
        checklist.insert(0, "MISSING TELEMETRY: Request payer bank UTR / 12-digit RRN before escalating to PSP.")
    if rule["category_id"] == "SETTLEMENT_HOLD_OR_DELAY" and not telemetry["merchant_ids"]:
        checklist.insert(0, "MISSING TELEMETRY: Confirm Merchant ID (MID) and settlement batch ID.")
    return checklist


def build_internal_note(
    ticket_id: str,
    tier: str,
    urgency: str,
    rule: dict[str, Any],
    telemetry: dict[str, Any],
    elapsed_hours: float,
) -> str:
    """Format a concise handoff summary for L2/L3 engineering queues."""
    refs = []
    if telemetry["merchant_ids"]:
        refs.append(f"MID={','.join(telemetry['merchant_ids'])}")
    if telemetry["order_ids"]:
        refs.append(f"Order={','.join(telemetry['order_ids'])}")
    if telemetry["utr_numbers"]:
        refs.append(f"UTR={','.join(telemetry['utr_numbers'])}")
    if telemetry["rrn_numbers"]:
        refs.append(f"RRN={','.join(telemetry['rrn_numbers'])}")
    if telemetry["error_codes"]:
        refs.append(f"Codes={','.join(telemetry['error_codes'])}")
    if telemetry["max_amount_inr"]:
        refs.append(f"MaxAmt=INR {telemetry['max_amount_inr']:,.2f}")

    ref_summary = " | ".join(refs) if refs else "No structured IDs detected"
    return (
        f"[{ticket_id}] Tier={tier} | Urgency={urgency} | Age={elapsed_hours}h | "
        f"Queue={rule['owner_queue']} | Category={rule['category_id']} | Telemetry: {ref_summary}"
    )


def build_llm_prompt(ticket: dict[str, Any], baseline: TriageResult) -> dict[str, str]:
    """Construct system and user prompts for optional LLM refinement."""
    system_prompt = (
        "You are an L2 Fintech & E-Commerce Technical Support Lead. "
        "Given a support ticket and deterministic telemetry extraction, return strictly valid JSON with keys: "
        '"support_tier" (L1|L2|L3), "urgency" (P1 - Critical|P2 - High|P3 - Standard), '
        '"root_cause_category" (short string), "resolution_note" (SLA-compliant external reply under 90 words), '
        'and "internal_escalation_note" (concise L2/L3 handoff summary).'
    )
    user_prompt = json.dumps(
        {
            "ticket": {
                "ticket_id": ticket.get("ticket_id", "CUSTOM-001"),
                "subject": ticket.get("subject", ""),
                "body": ticket.get("body", ""),
                "elapsed_hours": ticket.get("elapsed_hours", 0),
            },
            "deterministic_baseline": {
                "support_tier": baseline.support_tier,
                "urgency": baseline.urgency,
                "category_id": baseline.category_id,
                "extracted_telemetry": baseline.extracted_telemetry,
            },
        },
        indent=2,
    )
    return {"system": system_prompt, "user": user_prompt}


def _call_openai_chat(prompt: dict[str, str], api_key: str, model: str) -> dict[str, Any]:
    payload = {
        "model": model or "gpt-4o-mini",
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": prompt["system"]},
            {"role": "user", "content": prompt["user"]},
        ],
        "temperature": 0.2,
    }
    req = urllib.request.Request(
        "https://api.openai.com/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    content = data["choices"][0]["message"]["content"]
    return json.loads(content)


def _call_gemini_generate(prompt: dict[str, str], api_key: str, model: str) -> dict[str, Any]:
    target_model = model or "gemini-2.5-flash"
    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{target_model}:generateContent?key={api_key}"
    )
    payload = {
        "systemInstruction": {"parts": [{"text": prompt["system"]}]},
        "contents": [{"role": "user", "parts": [{"text": prompt["user"]}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    content = data["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(content)


def maybe_refine_with_llm(baseline: TriageResult) -> TriageResult:
    """Optionally refine the deterministic result using Gemini or OpenAI REST APIs."""
    provider = os.getenv("LLM_PROVIDER", "none").strip().lower()
    model = os.getenv("LLM_MODEL", "").strip()

    if provider in ("", "none"):
        return baseline

    try:
        if provider == "openai":
            key = os.getenv("OPENAI_API_KEY", "").strip()
            if not key:
                raise ValueError("OPENAI_API_KEY is not set")
            refined = _call_openai_chat(baseline.llm_prompt, key, model)
        elif provider == "gemini":
            key = os.getenv("GEMINI_API_KEY", "").strip()
            if not key:
                raise ValueError("GEMINI_API_KEY is not set")
            refined = _call_gemini_generate(baseline.llm_prompt, key, model)
        else:
            raise ValueError(f"Unsupported LLM_PROVIDER: {provider}")

        for field in ("support_tier", "urgency", "root_cause_category", "resolution_note", "internal_escalation_note"):
            if isinstance(refined.get(field), str) and refined[field].strip():
                setattr(baseline, field, refined[field].strip())
        baseline.mode = f"hybrid_llm ({provider})"
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, json.JSONDecodeError) as exc:
        baseline.llm_error = f"LLM fallback to deterministic mode: {exc}"
    return baseline


def _parse_elapsed_hours(raw_value: Any) -> float:
    """Safely parse ticket age in hours, clamping negatives to 0.0."""
    if raw_value in (None, ""):
        return 0.0
    hours = float(raw_value)
    if hours < 0 or hours > 87600:
        raise ValueError("elapsed_hours must be between 0 and 87600")
    return hours


def triage_ticket(ticket: dict[str, Any], use_llm: bool = True) -> TriageResult:
    """Run deterministic extraction/classification and optional LLM synthesis on one ticket."""
    ticket_id = str(ticket.get("ticket_id") or "CUSTOM-001")[:64]
    subject = str(ticket.get("subject") or "").strip()[:1000]
    body = str(ticket.get("body") or "").strip()[:10000]
    combined_text = f"{subject}\n{body}".strip()
    elapsed_hours = _parse_elapsed_hours(ticket.get("elapsed_hours"))

    telemetry = extract_telemetry(combined_text)
    rule, confidence = select_rule(combined_text)
    tier, urgency = compute_tier_and_urgency(rule, combined_text, telemetry, elapsed_hours)
    checklist = build_checklist(rule, telemetry)
    internal_note = build_internal_note(ticket_id, tier, urgency, rule, telemetry, elapsed_hours)

    result = TriageResult(
        ticket_id=ticket_id,
        support_tier=tier,
        urgency=urgency,
        category_id=rule["category_id"],
        root_cause_category=rule["label"],
        owner_queue=rule["owner_queue"],
        sla_window=rule["sla_window"],
        confidence=confidence,
        extracted_telemetry=telemetry,
        diagnostic_checklist=checklist,
        resolution_note=rule["external_template"],
        internal_escalation_note=internal_note,
        llm_prompt={"system": "", "user": ""},
    )
    result.llm_prompt = build_llm_prompt(ticket, result)
    return maybe_refine_with_llm(result) if use_llm else result


def load_sample_tickets(path: Path = DEFAULT_SAMPLE_PATH) -> list[dict[str, Any]]:
    """Load anonymized fintech and e-commerce tickets from JSON."""
    return json.loads(path.read_text(encoding="utf-8"))


HTML_DASHBOARD = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Fintech & E-Commerce AI Ticket Triage</title>
  <style>
    :root { --bg:#0b1020; --card:#121932; --border:#253156; --text:#e8eefc; --muted:#9fb0d8; --accent:#58a6ff; --p1:#f85149; --p2:#d29922; --p3:#3fb950; }
    * { box-sizing: border-box; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }
    body { margin: 0; background: var(--bg); color: var(--text); padding: 24px; }
    .container { max-width: 1120px; margin: 0 auto; display: grid; grid-template-columns: 1fr 1.15fr; gap: 20px; }
    .header { max-width: 1120px; margin: 0 auto 20px; }
    .header h1 { margin: 0 0 6px; font-size: 1.55rem; }
    .header p { margin: 0; color: var(--muted); font-size: 0.95rem; }
    .card { background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 18px; }
    label { display: block; font-size: 0.85rem; color: var(--muted); margin: 12px 0 6px; }
    input, textarea, select { width: 100%; background: #0d1327; color: var(--text); border: 1px solid var(--border); border-radius: 8px; padding: 10px; font-size: 0.92rem; }
    textarea { min-height: 125px; resize: vertical; }
    .presets { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 8px; }
    button { background: var(--accent); color: #081020; border: 0; border-radius: 8px; padding: 10px 14px; font-weight: 600; cursor: pointer; }
    button.preset { background: #1c274a; color: var(--text); border: 1px solid var(--border); font-size: 0.8rem; padding: 6px 10px; }
    button.preset:hover { border-color: var(--accent); }
    .badges { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
    .badge { padding: 4px 10px; border-radius: 999px; font-size: 0.8rem; font-weight: 700; background: #1e294d; }
    .p1 { background: rgba(248,81,73,0.18); color: #ff8e88; border: 1px solid var(--p1); }
    .p2 { background: rgba(210,153,34,0.18); color: #f0c05a; border: 1px solid var(--p2); }
    .p3 { background: rgba(63,185,80,0.18); color: #6ee787; border: 1px solid var(--p3); }
    pre, .note { background: #0d1327; border: 1px solid var(--border); border-radius: 8px; padding: 12px; white-space: pre-wrap; font-size: 0.86rem; line-height: 1.45; }
    ul { margin: 8px 0; padding-left: 18px; color: var(--text); font-size: 0.9rem; }
    @media (max-width: 860px) { .container { grid-template-columns: 1fr; } }
  </style>
</head>
<body>
  <div class="header">
    <h1>Fintech & E-Commerce AI Ticket Triage Engine</h1>
    <p>L1 vs. L2/L3 escalation classifier, UPI/settlement/order telemetry extractor, and SLA-compliant resolution drafter.</p>
  </div>
  <div class="container">
    <div class="card">
      <strong>1. Load Sample Incident or Paste Ticket</strong>
      <div class="presets" id="presets"></div>
      <label for="ticketId">Ticket ID</label>
      <input id="ticketId" value="CUSTOM-001" />
      <label for="subject">Subject</label>
      <input id="subject" placeholder="e.g., UPI QR payment debited but dashboard shows PENDING" />
      <label for="body">Raw Ticket Body</label>
      <textarea id="body" placeholder="Paste raw merchant or customer escalation details (UTR, RRN, MID, Order ID, error codes)..."></textarea>
      <label for="elapsedHours">Ticket Age (Hours)</label>
      <input id="elapsedHours" type="number" step="0.5" value="4" />
      <div style="margin-top:14px;">
        <button id="triageBtn">Run Triage Pipeline</button>
      </div>
    </div>
    <div class="card">
      <strong>2. Structured Triage Decision</strong>
      <div class="badges" id="badges" style="margin-top:10px;"></div>
      <div id="meta" style="color:var(--muted); font-size:0.88rem; margin-bottom:10px;">Submit a ticket to inspect tiering, telemetry, and SLA draft.</div>
      <label>Next L2/L3 Diagnostic Checklist</label>
      <ul id="checklist"></ul>
      <label>SLA-Compliant Merchant / Customer Draft</label>
      <div class="note" id="resolutionNote">-</div>
      <label>Internal Queue Handoff & Extracted Telemetry (JSON)</label>
      <pre id="rawJson">{}</pre>
    </div>
  </div>
  <script>
    const samples = __SAMPLES_JSON__;
    const presetsEl = document.getElementById("presets");

    function loadSample(s) {
      document.getElementById("ticketId").value = s.ticket_id;
      document.getElementById("subject").value = s.subject;
      document.getElementById("body").value = s.body;
      document.getElementById("elapsedHours").value = s.elapsed_hours;
      runTriage();
    }

    samples.forEach((s) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "preset";
      btn.textContent = s.ticket_id + " (" + s.domain + ")";
      btn.onclick = () => loadSample(s);
      presetsEl.appendChild(btn);
    });

    async function runTriage() {
      const payload = {
        ticket_id: document.getElementById("ticketId").value,
        subject: document.getElementById("subject").value,
        body: document.getElementById("body").value,
        elapsed_hours: parseFloat(document.getElementById("elapsedHours").value || "0")
      };
      const res = await fetch("/api/triage", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(payload)
      });
      const data = await res.json();
      if (!res.ok) {
        document.getElementById("badges").textContent = "";
        document.getElementById("meta").textContent = "Validation Error (" + res.status + "): " + (data.error || "Invalid request");
        return;
      }
      renderResult(data);
    }

    function renderResult(data) {
      const badgesEl = document.getElementById("badges");
      badgesEl.textContent = "";
      const urgClass = data.urgency.startsWith("P1") ? "p1" : (data.urgency.startsWith("P2") ? "p2" : "p3");
      [data.support_tier, data.urgency, "Conf " + Math.round(data.confidence * 100) + "%", data.mode].forEach((txt, idx) => {
        const span = document.createElement("span");
        span.className = "badge" + (idx === 1 ? " " + urgClass : "");
        span.textContent = txt;
        badgesEl.appendChild(span);
      });
      document.getElementById("meta").textContent = data.root_cause_category + " -> " + data.owner_queue + " | SLA: " + data.sla_window;
      const listEl = document.getElementById("checklist");
      listEl.textContent = "";
      data.diagnostic_checklist.forEach((item) => {
        const li = document.createElement("li");
        li.textContent = item;
        listEl.appendChild(li);
      });
      document.getElementById("resolutionNote").textContent = data.resolution_note;
      document.getElementById("rawJson").textContent = JSON.stringify({
        internal_escalation_note: data.internal_escalation_note,
        extracted_telemetry: data.extracted_telemetry
      }, null, 2);
    }

    document.getElementById("triageBtn").onclick = runTriage;
    if (samples.length > 0) loadSample(samples[0]);
  </script>
</body>
</html>
"""


def create_flask_app(sample_path: Path = DEFAULT_SAMPLE_PATH) -> Any:
    """Create and configure the lightweight Flask triage web dashboard and API."""
    from flask import Flask, Response, jsonify, request

    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
    samples = load_sample_tickets(sample_path) if sample_path.is_file() else []

    @app.after_request
    def apply_security_headers(response: Response) -> Response:
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'"
        )
        return response

    @app.get("/")
    def index() -> Response:
        safe_json = json.dumps(samples).replace("</", "<\\/")
        return Response(HTML_DASHBOARD.replace("__SAMPLES_JSON__", safe_json), mimetype="text/html")

    @app.get("/api/samples")
    def get_samples() -> Response:
        return jsonify(samples)

    @app.post("/api/triage")
    def api_triage() -> tuple[Response, int] | Response:
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify({"error": "Request body must be a JSON object."}), 400
        if not str(payload.get("subject", "")).strip() and not str(payload.get("body", "")).strip():
            return jsonify({"error": "Provide at least 'subject' or 'body'."}), 400
        try:
            result = triage_ticket(payload)
        except (TypeError, ValueError) as exc:
            return jsonify({"error": f"Invalid ticket field: {exc}"}), 400
        return jsonify(result.to_dict())

    return app


def print_cli_result(result: TriageResult) -> None:
    """Render structured triage output cleanly to stdout."""
    print(f"=== {result.ticket_id} ===")
    print(f"Tier / Urgency : {result.support_tier} | {result.urgency} (confidence={result.confidence})")
    print(f"Root Cause     : {result.root_cause_category} [{result.category_id}]")
    print(f"Owner / SLA    : {result.owner_queue} | {result.sla_window}")
    print(f"Telemetry      : {json.dumps(result.extracted_telemetry)}")
    print("Diagnostics    :")
    for idx, step in enumerate(result.diagnostic_checklist, start=1):
        print(f"  {idx}. {step}")
    print(f"External Draft : {result.resolution_note}")
    print(f"Internal Note  : {result.internal_escalation_note}")
    if result.llm_error:
        print(f"LLM Status     : {result.llm_error}")
    print()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fintech & E-Commerce AI Ticket Triage Engine")
    parser.add_argument("--batch", type=Path, help="Path to JSON ticket batch (defaults to sample_tickets.json)")
    parser.add_argument("--ticket-id", help="Run a single ticket ID from --batch / sample_tickets.json")
    parser.add_argument("--ticket", help="Ad-hoc raw ticket text to triage")
    parser.add_argument("--hours", type=float, default=4.0, help="Ticket age in hours for ad-hoc --ticket")
    parser.add_argument("--json", action="store_true", help="Output raw JSON instead of formatted text")
    parser.add_argument("--no-llm", action="store_true", help="Force deterministic rule engine only")
    parser.add_argument("--serve", action="store_true", help="Start Flask web dashboard and REST API")
    parser.add_argument("--host", default="127.0.0.1", help="Host for --serve mode")
    parser.add_argument("--port", type=int, default=5000, help="Port for --serve mode")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = parse_args(argv)

    if args.serve:
        app = create_flask_app()
        app.run(host=args.host, port=args.port, debug=False)
        return 0

    use_llm = not args.no_llm
    if args.ticket:
        results = [triage_ticket({"ticket_id": "ADHOC-001", "body": args.ticket, "elapsed_hours": args.hours}, use_llm=use_llm)]
    else:
        batch_path = args.batch or DEFAULT_SAMPLE_PATH
        tickets = load_sample_tickets(batch_path)
        if args.ticket_id:
            tickets = [t for t in tickets if t.get("ticket_id") == args.ticket_id]
            if not tickets:
                print(f"Ticket ID '{args.ticket_id}' not found in {batch_path}", file=sys.stderr)
                return 1
        results = [triage_ticket(t, use_llm=use_llm) for t in tickets]

    if args.json:
        print(json.dumps([r.to_dict() for r in results], indent=2))
    else:
        for res in results:
            print_cli_result(res)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
