# Fintech & E-Commerce AI Ticket Triage Engine

> Automated support triage engine bridging real-world **L2 Fintech (UPI / Merchant Settlement)** and **Global E-Commerce Escalation** operations with structured AI workflows.

Built to eliminate manual triage bottlenecks: ingests raw merchant or customer escalation text, extracts domain telemetry (`MID`, `UTR`, `RRN`, `ORD`, `SETTLE`, error codes, INR exposure), classifies support tier (`L1` vs. `L2` vs. `L3`), assigns urgency and SLA windows, and drafts an SLA-compliant resolution note.

---

## Why This Exists

From frontline and L2 production troubleshooting (UPI switch timeouts, settlement velocity holds, webhook signature mismatches, and stalled e-commerce refunds), most handle-time delays happen in the first 3 minutes:
1. Missing transaction/order identifiers aren't caught before escalating to engineering.
2. Critical merchant checkout outages (`HTTP 401` webhook failures) sit in the same queue as L1 invoice requests.
3. Support notes lack structured switch/ledger context for L2/L3 handoff.

This project models that triage pipeline as deterministic telemetry extraction + optional LLM synthesis (Gemini or OpenAI REST API, with automatic deterministic fallback when offline).

---

## Triage Workflow Architecture

```mermaid
flowchart TD
    A["Raw Merchant / Customer Ticket"] --> B["Telemetry Extractor (MID, UTR, RRN, Order ID, Error Codes, INR)"]
    B --> C["Rule-Based Root Cause Classifier"]
    C --> D["SLA & Exposure Escalator (Age, Amount, Blast Radius)"]
    D --> E{"Missing Required IDs?"}
    E -->|"Yes"| F["Prepend MISSING TELEMETRY Guardrail"]
    E -->|"No"| G["Attach Domain L2/L3 Diagnostic Checklist"]
    F --> H{"LLM_PROVIDER Configured?"}
    G --> H
    H -->|"gemini / openai"| I["Structured JSON Synthesis + Fallback Guard"]
    H -->|"none (default)"| J["Deterministic SLA Resolution & Escalation Draft"]
    I --> K["CLI Output / Flask Dashboard & /api/triage JSON"]
    J --> K
```

---

## Sample Input & Output

### Sample Input (`sample_tickets.json` -> `TKT-1001`)
```json
{
  "ticket_id": "TKT-1001",
  "channel": "Merchant Escalation Portal",
  "domain": "fintech_upi",
  "subject": "Customer debited via UPI QR but merchant dashboard shows PENDING for 18 hours",
  "body": "Merchant ID MID_904218 reports customer paid INR 4,850 via UPI Intent yesterday at 19:12 IST. Customer bank statement shows debit with UTR 434218990123 and RRN 991204881122, but BharatPe/PSP merchant ledger still marks tx as PENDING (PSP code U30). No webhook callback received on merchant POS terminal.",
  "elapsed_hours": 18
}
```

### Sample Output
```text
=== TKT-1001 ===
Tier / Urgency : L2 | P2 - High (confidence=0.97)
Root Cause     : UPI Pending / Deemed Timeout / Double Debit [UPI_DEEMED_OR_DOUBLE_DEBIT]
Owner / SLA    : L2 UPI Switch & PSP Reconciliation | 4 hours (NPCI / PSP Reconciliation SLA)
Telemetry      : {"merchant_ids": ["MID_904218"], "order_ids": [], "utr_numbers": ["434218990123"], "rrn_numbers": ["991204881122"], "settlement_batches": [], "error_codes": ["PENDING", "U30"], "amounts_inr": [4850.0], "max_amount_inr": 4850.0}
Diagnostics    :
  1. Query NPCI / PSP switch status using extracted UTR and RRN identifiers.
  2. Confirm whether transaction sits in DEEMED (T+1/T+2 auto-reversal) or SUCCESS pending merchant credit.
  3. Check POS/QR callback delivery logs and trigger manual ledger sync if switch confirms SUCCESS.
External Draft : We are tracing the referenced UPI transaction(s) directly against our PSP/NPCI reconciliation logs. Transactions in DEEMED or timeout state (such as PSP code U30/BT) either settle to the merchant upon switch confirmation or auto-reverse to the payer bank within the NPCI T+1/T+2 window. We will share the verified switch status within 4 hours.
Internal Note  : [TKT-1001] Tier=L2 | Urgency=P2 - High | Age=18.0h | Queue=L2 UPI Switch & PSP Reconciliation | Category=UPI_DEEMED_OR_DOUBLE_DEBIT | Telemetry: MID=MID_904218 | UTR=434218990123 | RRN=991204881122 | Codes=PENDING,U30 | MaxAmt=INR 4,850.00
```

---

## Project Files

| File | Purpose |
| :--- | :--- |
| `app.py` | Core telemetry extractor, L1/L2/L3 rule engine, optional Gemini/OpenAI synthesizer, CLI, and Flask web UI/API. |
| `sample_tickets.json` | 8 anonymized fintech UPI, settlement, webhook API, and e-commerce escalation scenarios. |
| `test_triage.py` | Unit tests covering telemetry parsing, tier/urgency routing, missing-ID guardrails, and Flask API endpoints. |
| `requirements.txt` | Minimal runtime dependency (`flask>=3.0.0` for web UI/API; CLI mode requires Python standard library only). |
| `.env.example` | Optional configuration template for `LLM_PROVIDER` (`gemini` / `openai` / `none`). |

---

## Local Setup & Usage

### 1. Clone & Setup Environment
```bash
git clone https://github.com/priyanshuuonlyy/fintech-ai-ticket-triage.git
cd fintech-ai-ticket-triage

python -m venv venv
# Windows:
venv\Scripts\activate
# macOS/Linux:
# source venv/bin/activate

pip install -r requirements.txt
```

### 2. Run in CLI Mode (Zero API Key Required)
```bash
# Run all 8 anonymized sample tickets
python app.py

# Inspect a single ticket as JSON
python app.py --ticket-id TKT-1002 --json

# Triage an ad-hoc raw ticket
python app.py --ticket "Merchant MID_441100 webhook failing HTTP 401 after key rotation" --hours 2
```

### 3. Run the Flask Web Dashboard & REST API
```bash
python app.py --serve --port 5000
```
Open `http://127.0.0.1:5000` in your browser to test preset incidents or submit raw tickets via `POST /api/triage`.

### 4. Enable Optional LLM Refinement
```bash
cp .env.example .env
# Set LLM_PROVIDER=gemini and GEMINI_API_KEY=... (or LLM_PROVIDER=openai and OPENAI_API_KEY=...)
```
If the API key is missing or unreachable, `app.py` automatically falls back to deterministic mode without crashing.

### 5. Run Automated Tests
```bash
python -m unittest -v test_triage.py
```

---

## Author

**Priyanshu Deshlan** · [priyanshuuonlyy@gmail.com](mailto:priyanshuuonlyy@gmail.com) · [GitHub](https://github.com/priyanshuuonlyy)
