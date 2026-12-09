"""Simplified and traditional call wording must resolve to the same quote."""
from domain import editions, journeys, phrases, seed, tickets
from domain.fields import tokens
from domain.variants import convert_traditional
from tests.desk import DeskTest

SIMPLIFIED = "团体优惠 从杉树总站 经荒原换乘站 到港湾站"
TRADITIONAL = "團體優惠 從杉樹總站 經荒原換乘站 到港灣站"


class ScriptParityTests(DeskTest):
    def register_variants(self, edition="WORDS"):
        editions.open_edition(self.conn, {"edition": edition, "expected_live": "APR-TICKETS"})
        revision = editions.edition_row(self.conn, edition)["edit_revision"]
        for row in self.conn.execute(
            "SELECT DISTINCT display_text, terminal_scope FROM fare_phrases "
            "WHERE edition=? AND locale='zh'", (edition,)
        ).fetchall():
            body = {"edition": edition, "expected_edit": revision,
                    "phrase": row["display_text"], "scope": row["terminal_scope"]}
            try:
                revision = phrases.put_variant(self.conn, body)["edit_revision"]
                revision = phrases.approve_variant(self.conn, {**body, "expected_edit": revision})["edit_revision"]
            except Exception:
                pass  # shared-character phrases already match without a separate twin

    def test_traditional_rendering_matches_the_curated_table(self):
        self.assertEqual(convert_traditional(SIMPLIFIED), TRADITIONAL)

    def test_traditional_wording_is_unrecognized_before_reviewed_variant(self):
        result = journeys.rewrite(self.conn, self.body(TRADITIONAL))
        self.assertEqual(result["state"], "clarification")
        self.assertFalse(result["candidates"])

    def test_both_scripts_return_identical_bundle_transfer_and_price(self):
        self.register_variants()
        proof = editions.manifest(self.conn, "WORDS")
        self.assertTrue(proof["releasable"], proof["issues"])
        seed.publish(self.conn, "WORDS", "APR-TICKETS")

        simple = tickets.make_quote(self.conn, self.body(SIMPLIFIED))
        traditional = tickets.make_quote(self.conn, self.body(TRADITIONAL))
        self.assertEqual(simple["state"], "quoted")
        self.assertEqual(traditional["state"], "quoted")
        left, right = simple["quotes"][0], traditional["quotes"][0]
        self.assertEqual(left["bundle_code"], right["bundle_code"])
        self.assertEqual(simple["intent"]["transfer"], traditional["intent"]["transfer"])
        self.assertEqual(left["itinerary"]["first"]["segment_code"], right["itinerary"]["first"]["segment_code"])
        self.assertEqual(left["itinerary"]["second"]["segment_code"], right["itinerary"]["second"]["segment_code"])
        self.assertEqual(left["price_cents"], right["price_cents"])
        self.assertEqual(left["price_cents"], 42000)

    def test_variant_keeps_the_same_review_evidence_as_its_source(self):
        self.register_variants()
        variant = self.conn.execute(
            "SELECT * FROM fare_phrases WHERE edition='WORDS' AND normalization=?",
            (" ".join(tokens("團體優惠")),),
        ).fetchone()
        source = self.conn.execute(
            "SELECT * FROM fare_phrases WHERE edition='WORDS' AND normalization=?",
            (" ".join(tokens("团体优惠")),),
        ).fetchone()
        self.assertEqual(variant["evidence"], source["evidence"])
        self.assertEqual(variant["target_code"], source["target_code"])
        self.assertEqual(variant["approved"], 1)

    def body(self, query):
        return {"day": "2042-04-22", "origin": "CEDAR", "locale": "zh",
                "passengers": 12, "query": query}
