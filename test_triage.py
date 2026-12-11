"""Unit tests for Fintech & E-Commerce AI Ticket Triage Engine."""

import unittest

from app import create_flask_app, extract_telemetry, load_sample_tickets, triage_ticket


class TestTriageEngine(unittest.TestCase):
    def test_extract_telemetry_fintech_identifiers(self) -> None:
        text = "Merchant MID_904218 paid INR 4,850 UTR 434218990123 RRN 991204881122 code U30 PENDING"
        tel = extract_telemetry(text)
        self.assertEqual(tel["merchant_ids"], ["MID_904218"])
        self.assertEqual(tel["utr_numbers"], ["434218990123"])
        self.assertEqual(tel["rrn_numbers"], ["991204881122"])
        self.assertEqual(tel["max_amount_inr"], 4850.0)
        self.assertIn("U30", tel["error_codes"])
        self.assertIn("PENDING", tel["error_codes"])

    def test_sample_tickets_cover_l1_l2_l3(self) -> None:
        samples = load_sample_tickets()
        results = {t["ticket_id"]: triage_ticket(t, use_llm=False) for t in samples}

        self.assertEqual(results["TKT-1001"].support_tier, "L2")
        self.assertEqual(results["TKT-1001"].category_id, "UPI_DEEMED_OR_DOUBLE_DEBIT")

        self.assertEqual(results["TKT-1002"].support_tier, "L2")
        self.assertEqual(results["TKT-1002"].urgency, "P1 - Critical")
        self.assertEqual(results["TKT-1002"].category_id, "SETTLEMENT_HOLD_OR_DELAY")

        self.assertEqual(results["TKT-1003"].support_tier, "L1")
        self.assertEqual(results["TKT-1003"].urgency, "P3 - Standard")

        self.assertEqual(results["TKT-1006"].support_tier, "L3")
        self.assertEqual(results["TKT-1006"].urgency, "P1 - Critical")
        self.assertEqual(results["TKT-1006"].category_id, "API_WEBHOOK_OUTAGE")

    def test_missing_utr_flags_checklist(self) -> None:
        result = triage_ticket(
            {"ticket_id": "T-NO-UTR", "subject": "UPI QR pending", "body": "Customer paid via UPI QR, still pending", "elapsed_hours": 2},
            use_llm=False,
        )
        self.assertTrue(result.diagnostic_checklist[0].startswith("MISSING TELEMETRY:"))

    def test_flask_api_endpoints(self) -> None:
        flask_app = create_flask_app()
        client = flask_app.test_client()

        resp = client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"Fintech & E-Commerce AI Ticket Triage Engine", resp.data)

        bad_resp = client.post("/api/triage", json={})
        self.assertEqual(bad_resp.status_code, 400)

        ok_resp = client.post(
            "/api/triage",
            json={
                "ticket_id": "API-01",
                "subject": "UPI DEEMED transaction U30",
                "body": "Merchant MID_112233 reports UTR 434200001111 stuck PENDING for INR 2500",
                "elapsed_hours": 6,
            },
        )
        self.assertEqual(ok_resp.status_code, 200)
        self.assertEqual(ok_resp.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(ok_resp.headers.get("X-Frame-Options"), "DENY")
        payload = ok_resp.get_json()
        self.assertEqual(payload["support_tier"], "L2")
        self.assertEqual(payload["extracted_telemetry"]["utr_numbers"], ["434200001111"])

    def test_flask_security_and_validation_guards(self) -> None:
        flask_app = create_flask_app()
        client = flask_app.test_client()

        bad_hours = client.post(
            "/api/triage",
            json={"subject": "UPI test", "body": "Checking hours validation", "elapsed_hours": "not-a-number"},
        )
        self.assertEqual(bad_hours.status_code, 400)

        oversized = client.post(
            "/api/triage",
            data=("{" + '"body":"' + ("x" * (70 * 1024)) + '"}'),
            content_type="application/json",
        )
        self.assertEqual(oversized.status_code, 413)


if __name__ == "__main__":
    unittest.main()
