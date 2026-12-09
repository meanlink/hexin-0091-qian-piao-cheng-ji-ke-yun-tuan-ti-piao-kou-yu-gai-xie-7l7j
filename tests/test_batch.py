"""Batch register processing: isolation, idempotent retries and throughput."""
import time

from domain import batch, editions, journeys, seed, tickets
from runtime import dispatch
from runtime.errors import BusinessError
from tests.desk import DeskTest

SIMPLIFIED = "团体优惠 从杉树总站 经荒原换乘站 到港湾站"


def entry(record_id, **changes):
    return {"record_id": record_id, "day": "2042-04-22", "origin": "CEDAR",
            "locale": "zh", "passengers": 12, "query": SIMPLIFIED, **changes}


class BatchValidationTests(DeskTest):
    def test_missing_record_id_is_reported_per_record_not_raised(self):
        outcome = tickets.price_batch(self.conn, {"records": [
            {"day": "2042-04-22", "origin": "CEDAR", "locale": "zh", "passengers": 12, "query": SIMPLIFIED},
        ]})
        self.assertEqual(outcome["failed"], 1)
        self.assertEqual(outcome["results"][0]["state"], "failed")

    def test_duplicate_record_id_is_reported_per_record(self):
        outcome = tickets.price_batch(self.conn, {"records": [entry("A"), entry("A")]})
        self.assertEqual(outcome["failed"], 1)
        self.assertEqual(outcome["results"][1]["error"], "duplicate_record")

    def test_batch_size_is_bounded(self):
        with self.assertRaisesRegex(BusinessError, "at most"):
            tickets.price_batch(self.conn, {"records": [entry(f"R{i}") for i in range(batch.BATCH_LIMIT + 1)]})

    def test_empty_batch_is_rejected(self):
        with self.assertRaisesRegex(BusinessError, "non-empty list"):
            tickets.price_batch(self.conn, {"records": []})


class BatchProcessingTests(DeskTest):
    def test_one_bad_record_keeps_the_rest_of_the_batch_running(self):
        good = entry("GOOD")
        broken = entry("BAD", day="not-a-date")
        unknown = entry("CLARIFY", query="三十个表兄弟 到港湾站")
        outcome = tickets.price_batch(self.conn, {"records": [good, broken, unknown]})
        self.assertEqual(outcome["batch_size"], 3)
        self.assertEqual(outcome["failed"], 1)
        self.assertEqual(outcome["processed"], 2)
        by_id = {row["record_id"]: row for row in outcome["results"]}
        self.assertEqual(by_id["GOOD"]["state"], "quoted")
        self.assertEqual(by_id["BAD"]["state"], "failed")
        self.assertEqual(by_id["CLARIFY"]["state"], "clarification")

    def test_retry_reuses_quotes_and_never_duplicates_them(self):
        payload = {"records": [entry("R1"), entry("R2")]}
        first = tickets.price_batch(self.conn, payload)
        rows_after_first = self.conn.execute("SELECT count(*) FROM ticket_quotes").fetchone()[0]
        codes_first = [row["quotes"][0]["quote_code"] for row in first["results"]]

        second = tickets.price_batch(self.conn, payload)
        rows_after_second = self.conn.execute("SELECT count(*) FROM ticket_quotes").fetchone()[0]
        codes_second = [row["quotes"][0]["quote_code"] for row in second["results"]]

        self.assertEqual(rows_after_first, rows_after_second)
        self.assertEqual(codes_first, codes_second)
        self.assertTrue(all(row["quotes"][0]["reused"] for row in second["results"]))

    def test_different_party_sizes_keep_distinct_quotes_on_one_journey(self):
        payload = {"records": [entry("SMALL", passengers=5), entry("LARGE", passengers=12)]}
        outcome = tickets.price_batch(self.conn, payload)
        small, large = (row["quotes"][0] for row in outcome["results"])
        self.assertNotEqual(small["quote_code"], large["quote_code"])
        self.assertEqual(small["price_cents"], 5 * 3500)
        self.assertEqual(large["price_cents"], 12 * 3500)
        # The two packages never share a quote code even though they share itineraries.
        small_codes = {q["quote_code"] for row in outcome["results"] if row["record_id"] == "SMALL"
                       for q in row["quotes"]}
        large_codes = {q["quote_code"] for row in outcome["results"] if row["record_id"] == "LARGE"
                       for q in row["quotes"]}
        self.assertTrue(small_codes.isdisjoint(large_codes))

    def test_old_quote_and_its_evidence_remain_available_after_retry(self):
        outcome = tickets.price_batch(self.conn, {"records": [entry("R1")]})
        code = outcome["results"][0]["quotes"][0]["quote_code"]
        tickets.price_batch(self.conn, {"records": [entry("R1")]})
        stored = tickets.quote_status(self.conn, {"quote_code": code})
        self.assertEqual(stored["status"], "offered")
        self.assertEqual(stored["price_cents"], 42000)

    def test_a_later_dictionary_does_not_rewrite_an_effective_quote(self):
        outcome = tickets.price_batch(self.conn, {"records": [entry("R1")]})
        quote = outcome["results"][0]["quotes"][0]
        editions.open_edition(self.conn, {"edition": "NEW", "expected_live": "APR-TICKETS"})
        seed.publish(self.conn, "NEW", "APR-TICKETS")
        # The stored quote keeps its original edition stamp and price.
        stored = tickets.quote_status(self.conn, {"quote_code": quote["quote_code"]})
        self.assertEqual(stored["edition"], "APR-TICKETS")
        self.assertEqual(stored["price_cents"], quote["price_cents"])
        # The same record against the new head yields a new holdable quote and
        # leaves the old row in place rather than reusing an unholdable old edition.
        refreshed = tickets.price_batch(self.conn, {"records": [entry("R1")]})
        new_quote = refreshed["results"][0]["quotes"][0]
        self.assertEqual(refreshed["results"][0]["edition"], "NEW")
        self.assertNotEqual(new_quote["quote_code"], quote["quote_code"])
        self.assertEqual(new_quote["reused"], False)
        first_count = len(outcome["results"][0]["quotes"])
        second_count = len(refreshed["results"][0]["quotes"])
        self.assertEqual(
            self.conn.execute("SELECT count(*) FROM ticket_quotes").fetchone()[0],
            first_count + second_count,
        )
        # Re-running under the new edition reuses its own quote without duplicates.
        again = tickets.price_batch(self.conn, {"records": [entry("R1")]})
        self.assertEqual(again["results"][0]["quotes"][0]["quote_code"], new_quote["quote_code"])
        self.assertTrue(again["results"][0]["quotes"][0]["reused"])

    def test_rewrite_batch_is_read_only_and_returns_fare_transfer_intent(self):
        outcome = journeys.rewrite_batch(self.conn, {"records": [entry("R1")]})
        row = outcome["results"][0]
        self.assertEqual(row["state"], "qualified")
        self.assertEqual(row["intent"]["transfer"], "MOOR")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM ticket_quotes").fetchone()[0], 0)

    def test_dispatch_replays_the_same_batch_request_with_its_idempotency_key(self):
        self.conn.commit()
        payload = {"records": [entry("R1")]}
        first = dispatch.invoke("price-batch", payload, "operator", self.db, request_key="BATCH-1")
        second = dispatch.invoke("price-batch", payload, "operator", self.db, request_key="BATCH-1")
        self.assertEqual(
            first["results"][0]["quotes"][0]["quote_code"],
            second["results"][0]["quotes"][0]["quote_code"],
        )
        with self.assertRaisesRegex(BusinessError, "different body"):
            dispatch.invoke("price-batch", {"records": [entry("R2")]}, "operator", self.db,
                            request_key="BATCH-1")


class BatchThroughputTests(DeskTest):
    def test_three_hundred_records_meet_the_two_second_desk_target(self):
        records = [entry(f"R{i:03d}", passengers=5 + (i % 10)) for i in range(300)]
        started = time.perf_counter()
        outcome = tickets.price_batch(self.conn, {"records": records})
        elapsed = time.perf_counter() - started
        self.assertEqual(outcome["batch_size"], 300)
        self.assertEqual(outcome["failed"], 0)
        self.assertLess(elapsed, 2.0, f"batch took {elapsed:.3f}s")
        quoted = [row for row in outcome["results"] if row["state"] == "quoted"]
        self.assertGreaterEqual(len(quoted) / 300, 0.95)
