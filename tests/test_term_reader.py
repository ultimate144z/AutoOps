import json
import threading
import unittest
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer

from services.autoops.autoops.late_terms import LateCreditTerms, TermReading, resolve_reading
from services.autoops.autoops.term_reader import LocalTermReader, ReaderUnavailable


CLAUSE = "Goods arriving five or more days late carry a credit of 2.5% on their price."
GOOD = {"percent_quote": "2.5%", "days_quote": "five or more days late", "last_day_without_credit": 4,
        "first_day_with_credit": 5, "kind": "flat_percentage"}


class FakeOllama:
    """A loopback server that returns scripted chat replies, so the real HTTP client is exercised."""

    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                outer.requests.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                status, content = outer.replies.pop(0)
                body = json.dumps({"done": True, "message": {"content": content}}).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class LocalTermReaderTests(unittest.TestCase):
    def serve(self, *replies):
        fake = FakeOllama(*replies)
        self.addCleanup(fake.close)
        return fake

    def test_a_valid_reply_becomes_quotes_that_code_can_resolve(self):
        fake = self.serve((200, json.dumps(GOOD)))
        reading = LocalTermReader(fake.port, "qwen2.5:1.5b")(CLAUSE)
        self.assertEqual(reading, TermReading("five or more days late", "2.5%", model_grace_days=4))
        self.assertEqual(resolve_reading(CLAUSE, reading), LateCreditTerms(4, Decimal("2.5")))

    def test_the_clause_is_sent_as_marked_evidence(self):
        fake = self.serve((200, json.dumps(GOOD)))
        LocalTermReader(fake.port, "qwen2.5:1.5b")(CLAUSE)
        request, = fake.requests
        self.assertEqual(request["format"], "json")
        self.assertEqual(request["options"]["temperature"], 0)
        self.assertIn(CLAUSE, request["messages"][-1]["content"])
        self.assertNotIn(CLAUSE, request["messages"][0]["content"])

    def test_the_same_clause_always_sends_the_same_request(self):
        """A random marker once changed the prompt on every call, and a borderline clause got two different answers."""
        fake = self.serve(*[(200, json.dumps(GOOD))] * 3)
        reader = LocalTermReader(fake.port, "qwen2.5:1.5b")
        for clause in (CLAUSE, CLAUSE, CLAUSE + " Freight is excluded."):
            reader(clause)
        first, second, other = fake.requests
        self.assertEqual(first, second)
        self.assertNotEqual(first["messages"][-1]["content"].split("\n")[0], other["messages"][-1]["content"].split("\n")[0])

    def test_a_wrong_number_from_the_model_never_reaches_the_terms(self):
        fake = self.serve((200, json.dumps({**GOOD, "last_day_without_credit": 5, "first_day_with_credit": 6})))
        reading = LocalTermReader(fake.port, "qwen2.5:1.5b")(CLAUSE)
        self.assertEqual(reading.model_grace_days, 5)
        self.assertEqual(resolve_reading(CLAUSE, reading), LateCreditTerms(4, Decimal("2.5")))

    def test_an_unsupported_clause_returns_no_reading(self):
        fake = self.serve((200, json.dumps({**GOOD, "kind": "grows_with_time"})))
        self.assertIsNone(LocalTermReader(fake.port, "qwen2.5:1.5b")(CLAUSE))

    def test_one_repair_is_attempted_before_the_reader_gives_up(self):
        fake = self.serve((200, "not json"), (200, json.dumps(GOOD)))
        self.assertIsNotNone(LocalTermReader(fake.port, "qwen2.5:1.5b")(CLAUSE))
        fake = self.serve((200, "not json"), (200, json.dumps({"kind": "flat_percentage"})))
        with self.assertRaises(ReaderUnavailable):
            LocalTermReader(fake.port, "qwen2.5:1.5b")(CLAUSE)

    def test_code_refuses_replies_with_other_fields_types_or_kinds(self):
        for change in ({"credit_pct": "9"}, {"days_quote": 5}, {"last_day_without_credit": "4"}, {"kind": "approve_payment"}, {"percent_quote": "x" * 401}):
            with self.subTest(change=change):
                reply = (200, json.dumps({**GOOD, **change}))
                fake = self.serve(reply, reply)
                with self.assertRaises(ReaderUnavailable):
                    LocalTermReader(fake.port, "qwen2.5:1.5b")(CLAUSE)
                self.assertEqual(len(fake.requests), 2)

    def test_a_failed_or_missing_server_is_reported_as_unavailable(self):
        fake = self.serve((500, "{}"))
        with self.assertRaises(ReaderUnavailable):
            LocalTermReader(fake.port, "qwen2.5:1.5b")(CLAUSE)
        closed = FakeOllama()
        closed.close()
        with self.assertRaises(ReaderUnavailable):
            LocalTermReader(closed.port, "qwen2.5:1.5b")(CLAUSE)

    def test_cloud_and_malformed_model_names_are_refused(self):
        for model in ("qwen3:4b-cloud", "../x", "qwen"):
            with self.assertRaises(ValueError):
                LocalTermReader(11434, model)


if __name__ == "__main__":
    unittest.main()
