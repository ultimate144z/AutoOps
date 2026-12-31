import unittest
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

from services.autoops.autoops.case_api import review_templates
from services.autoops.autoops.review_policy import Role


CLAUSE = "CT-007-BASE §5.1"


def page(occurred_at=datetime(2026, 3, 1, tzinfo=timezone.utc), **changes):
    record = {
        "summary": {"vendor_id": "V-007", "currency": "USD", "total": "500.00", "calculated_total": "500.00",
                    "findings": ["receipt_after_due_date"],
                    "lines": [{"po": "PO-7", "line": "10", "ordered": "50", "received": "50", "billed": "50",
                               "price_variances_pct": ["10.000000", "0.250000", None]}]},
        "evidence": {"quarantined": [], "hits": [{"id": CLAUSE, "page": 1, "text": "Goods <b>over</b> 3 days late earn 2%."}]},
        "proposal": {"action": "SHORT_PAY", "rationale": "The goods were late.", "clause_ids": [CLAUSE], "vendor_draft": None},
        "amount": "490.00", **changes}
    case = {"case_id": "C-1", "invoice_id": "INV-7", "as_of": date(2026, 3, 1), "current_status": "AWAITING_APPROVAL",
            "erp_action_id": None, "reviewed_hash": "0" * 64}
    user = SimpleNamespace(user_id="manager", role=Role.AP_MANAGER, csrf="token")
    return review_templates().get_template("case.html").render(
        case=case, record=record, user=user, events=[(1, "ERP_VERIFIED", occurred_at)],
        can_edit=False, can_decide=True, edit_actions=[])


class CaseViewTests(unittest.TestCase):
    def test_labels_and_percentages_are_readable(self):
        html = page()
        for expected in ("AP Manager", "ERP verified", "10%, 0.25%, —", "Awaiting Approval"):
            self.assertIn(expected, html)
        self.assertNotIn("10.000000", html)

    def test_event_times_are_converted_to_utc(self):
        """PostgreSQL returns times in the server's own zone, and the page once labelled a local time as UTC."""
        html = page(datetime(2026, 3, 1, 10, 23, 27, tzinfo=timezone(timedelta(hours=-5))))
        self.assertIn("15:23:27 UTC", html)
        self.assertNotIn("10:23:27", html)

    def test_findings_that_wait_for_contract_terms_read_as_plain_sentences(self):
        html = page(summary={"vendor_id": "V-007", "currency": "USD", "total": "1.00", "calculated_total": "1.00", "lines": [],
                             "findings": ["received_after_due_date_terms_pending", "discount_window_open_terms_pending"]})
        self.assertIn("Received after the due date", html)
        self.assertIn("Early-payment discount may apply", html)
        self.assertNotIn("terms pending", html)

    def test_the_reviewer_sees_the_contract_terms_and_how_they_were_read(self):
        terms = {"grace_days": 3, "credit_pct": "2", "days_late": 4, "source": "patterns"}
        html = page(contract_terms=terms)
        for expected in ("Contract terms used", "2%", "More than 3 days late", "4 days", "Fixed patterns"):
            self.assertIn(expected, html)
        self.assertNotIn("local model", html)
        self.assertIn("Fixed patterns, confirmed by a local model", page(contract_terms={**terms, "source": "patterns_and_model"}))

    def test_wording_chosen_by_the_model_is_marked_and_escaped(self):
        html = page(contract_terms={"grace_days": 1, "credit_pct": "2", "days_late": 1, "source": "model"},
                    term_reading={"days_quote": "<script>3 days</script>", "percent_quote": "2%"})
        self.assertIn("A local model selected this wording", html)
        self.assertIn("More than 1 day late", html)
        self.assertIn("&lt;script&gt;3 days", html)
        self.assertNotIn("<script>", html)

    def test_cases_without_contract_terms_show_no_terms_section(self):
        self.assertNotIn("Contract terms used", page())


if __name__ == "__main__":
    unittest.main()
