"""Traditional-Chinese variant registration and its review evidence."""
from domain import editions, phrases, seed
from domain.fields import tokens as tokens_
from domain.variants import convert_traditional, is_traditional
from runtime.errors import BusinessError
from tests.desk import DeskTest


class VariantTests(DeskTest):
    def setUp(self):
        super().setUp()
        editions.open_edition(self.conn, {"edition": "WORDS", "expected_live": "APR-TICKETS"})
        self.revision = self.conn.execute(
            "SELECT edit_revision FROM fare_editions WHERE edition='WORDS'"
        ).fetchone()[0]

    def propose(self, phrase="团体优惠", scope="*"):
        body = {"edition": "WORDS", "expected_edit": self.revision, "phrase": phrase, "scope": scope}
        result = phrases.put_variant(self.conn, body)
        self.revision = result["edit_revision"]
        return body, result

    def approve(self, body):
        result = phrases.approve_variant(self.conn, {**body, "expected_edit": self.revision})
        self.revision = result["edit_revision"]
        return result

    def test_curated_table_renders_the_registered_traditional_wording(self):
        self.assertEqual(
            convert_traditional("团体优惠 从杉树总站 经荒原换乘站 到港湾站"),
            "團體優惠 從杉樹總站 經荒原換乘站 到港灣站",
        )
        self.assertTrue(is_traditional("團體優惠"))
        self.assertFalse(is_traditional("团体优惠"))

    def test_variant_copies_target_scope_code_revision_and_evidence(self):
        body, proposed = self.propose()
        row = proposed["phrase"]
        source = phrases.phrase_list(self.conn, "WORDS")
        original = next(item for item in source
                        if item["normalization"] == " ".join(tokens_("团体优惠"))
                        and item["terminal_scope"] == "*")
        self.assertEqual(row["normalization"], " ".join(tokens_("團體優惠")))
        self.assertEqual(row["target_scope"], original["target_scope"])
        self.assertEqual(row["target_code"], original["target_code"])
        self.assertEqual(row["target_revision"], original["target_revision"])
        self.assertEqual(row["evidence"], original["evidence"])
        self.assertEqual(row["approved"], 0)
        self.assertEqual(proposed["derivation"], "curated_simplified_to_traditional")

    def test_variant_must_be_reviewed_before_it_is_live(self):
        body, _ = self.propose()
        issues = {item["rule"] for item in editions.manifest(self.conn, "WORDS")["issues"]}
        self.assertIn("needs_review", issues)
        approved = self.approve(body)["phrase"]
        self.assertEqual(approved["approved"], 1)

    def test_unchanged_phrase_has_no_variant_to_register(self):
        with self.assertRaisesRegex(BusinessError, "no curated traditional variant"):
            self.propose("不要")

    def test_traditional_input_cannot_seed_a_variant(self):
        with self.assertRaisesRegex(BusinessError, "simplified source phrase"):
            self.propose("團體優惠")
    def test_unknown_simplified_source_is_rejected(self):
        body = {"edition": "WORDS", "expected_edit": self.revision,
                "phrase": "毫无记录的说法", "scope": "*"}
        with self.assertRaisesRegex(BusinessError, "No simplified phrase"):
            phrases.put_variant(self.conn, body)

    def test_unreviewed_source_blocks_its_variant(self):
        request = {"edition": "WORDS", "expected_edit": self.revision, "locale": "zh",
                   "phrase": "新说法", "scope": "CEDAR", "target_scope": "bundle",
                   "target_code": "COAST-GROUP", "target_revision": 1, "evidence": "CALL-ARCHIVE-40"}
        self.revision = phrases.put_phrase(self.conn, request)["edit_revision"]
        with self.assertRaisesRegex(BusinessError, "source phrase must be reviewed"):
            self.propose("新说法", "CEDAR")

    def test_approving_variant_with_changed_evidence_is_refused(self):
        body, _ = self.propose()
        with self.assertRaisesRegex(BusinessError, "Evidence changed"):
            phrases.approve_variant(self.conn, {**body, "expected_edit": self.revision,
                                                "evidence": "OTHER-EVIDENCE"})

    def test_published_edition_rejects_variant_edits(self):
        editions.open_edition(self.conn, {"edition": "LIVE2", "expected_live": "APR-TICKETS"})
        seed.publish(self.conn, "LIVE2", "APR-TICKETS")
        body = {"edition": "LIVE2", "expected_edit": 0, "phrase": "团体优惠", "scope": "*"}
        with self.assertRaisesRegex(BusinessError, "immutable"):
            phrases.put_variant(self.conn, body)
