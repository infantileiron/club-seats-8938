"""Regression tests for equivalent genre/type label writings.

The catalog and member histories may spell one type with full-width or
half-width characters and different casing. Ranking must treat those writings
as equivalent so the earlier enqueued member keeps the correct position, while
the original spellings remain stored and readable.
"""

import http.client
import json
import tempfile
import unittest
from pathlib import Path
from threading import Thread

from app import releases
from app.access import Actor
from app.domain.contracts import POLICY
from app.domain.engine import evaluate
from app.domain.labels import canonical_label, canonical_labels
from app.http_api import create_server
from app.service import CatalogService
from tests.support import CatalogCase, VIEWER

VARIANT_FAMILY = ["Sci-Fi", "SCI-FI", "sci-fi", "ＳＣＩ－ＦＩ", "ｓｃｉ－ｆｉ", "Sci－Fi"]
FULL_WIDTH_PAIR = ["ＳＣＩ－ＦＩ", "Ｃｏａｓｔ"]
HALF_WIDTH_PAIR = ["Sci-Fi", "Coast"]

VIEW_TOKEN = "genre-viewer-token-local-only-0001"
EDIT_TOKEN = "genre-editor-token-local-only-0002"
PUBLISH_TOKEN = "genre-publisher-token-local-only-0003"


def screening_record(genres=None, start=500):
    return {"id": "GX-SHOW", "kind": "screening", "film": "gx-film",
            "title": "类型等价场次", "genres": list(genres or HALF_WIDTH_PAIR),
            "start": start, "seats": 20, "accessible": 2}


def waiting_record(mid, member, joined, genres, history_minute=480,
                   window_from=300, window_until=600):
    return {"id": mid, "kind": "waiting", "member": member, "joined": joined,
            "size": 1, "access": 0, "from": window_from, "until": window_until,
            "history": [{"film": "gx-watched", "genres": list(genres),
                         "minute": history_minute}]}


# Isolated in-memory incident: times keep only the three rows in play.
INCIDENT_QUERY = {"screening": "GX-SHOW", "minute": 495}


def incident_rows(screening_genres, early_genres, late_genres):
    return [
        screening_record(screening_genres),
        waiting_record("GX-EARLY", "gx-early", 470, early_genres),
        waiting_record("GX-LATE", "gx-late", 485, late_genres),
    ]


# End-to-end timing uses a late start (700) outside the seed queues' windows
# so the published search for GX-SHOW contains exactly the story members.
E2E_QUERY = {"screening": "GX-SHOW", "minute": 690}


def e2e_events():
    return [
        {"id": "GX-SHOW", "sequence": 1,
         "record": screening_record(HALF_WIDTH_PAIR, start=700)},
        {"id": "GX-EARLY", "sequence": 1,
         "record": waiting_record("GX-EARLY", "gx-early", 660, FULL_WIDTH_PAIR,
                                  history_minute=675, window_from=200, window_until=800)},
        {"id": "GX-LATE", "sequence": 1,
         "record": waiting_record("GX-LATE", "gx-late", 675, HALF_WIDTH_PAIR,
                                  history_minute=675, window_from=200, window_until=800)},
    ]


class CanonicalLabelTests(unittest.TestCase):
    def test_all_writings_of_one_type_share_a_key(self):
        self.assertEqual({canonical_label(value) for value in VARIANT_FAMILY}, {"sci-fi"})
        self.assertEqual(
            canonical_labels(["Sci-Fi", "ＳＣＩ－ＦＩ", "sci-fi", "SCI-FI"]),
            frozenset({"sci-fi"}),
        )
        self.assertEqual(
            canonical_labels(["Ｃｏａｓｔ", "Coast", "coast"]), frozenset({"coast"}))

    def test_distinct_types_remain_distinct(self):
        self.assertNotEqual(canonical_label("Sci-Fi"), canonical_label("Music"))
        self.assertNotEqual(canonical_label("coast"), canonical_label("urban"))

    def test_irregular_values_are_safe(self):
        self.assertEqual(canonical_label(None), "")
        self.assertEqual(canonical_labels(None), frozenset())
        self.assertEqual(canonical_labels([None, 1, "", "   ", "ＳＣＩ－ＦＩ"]),
                         frozenset({"sci-fi"}))


class GenreOrderTests(CatalogCase):
    def test_reported_incident_earlier_joiner_keeps_first_place(self):
        # Catalog uses half-width mixed case; the later joiner's history
        # happens to match it literally while the earlier joiner used a
        # full-width variant. Before normalization the later joiner was moved
        # ahead, producing the wrong temporary hold.
        result = evaluate(INCIDENT_QUERY,
                          incident_rows(HALF_WIDTH_PAIR, FULL_WIDTH_PAIR, HALF_WIDTH_PAIR),
                          POLICY, {})
        self.assertEqual([item["id"] for item in result["items"]], ["GX-EARLY", "GX-LATE"])
        self.assertEqual([item["rank"] for item in result["items"]], [1, 2])

    def test_order_is_invariant_to_every_spelling_combination(self):
        for screening_spelling in VARIANT_FAMILY:
            screening_genres = [screening_spelling, "Coast"]
            for early_spelling in VARIANT_FAMILY:
                early_genres = [early_spelling, "Ｃｏａｓｔ"]
                for late_spelling in VARIANT_FAMILY:
                    late_genres = [late_spelling, "coast"]
                    with self.subTest(screening=screening_spelling,
                                      early=early_spelling, late=late_spelling):
                        result = evaluate(
                            INCIDENT_QUERY,
                            incident_rows(screening_genres, early_genres, late_genres),
                            POLICY, {},
                        )
                        self.assertEqual(
                            [item["id"] for item in result["items"]],
                            ["GX-EARLY", "GX-LATE"],
                        )
                        self.assertEqual([item["rank"] for item in result["items"]], [1, 2])

    def test_identical_records_tie_break_by_join_time_then_id(self):
        rows = [
            screening_record(),
            waiting_record("GX-B", "gx-b", 470, ["sci-fi"]),
            waiting_record("GX-A", "gx-a", 470, ["ＳＣＩ－ＦＩ"]),
        ]
        result = evaluate(INCIDENT_QUERY, rows, POLICY, {})
        self.assertEqual([item["id"] for item in result["items"]], ["GX-A", "GX-B"])
        self.assertEqual([item["rank"] for item in result["items"]], [1, 2])

    def test_published_search_reads_order_and_raw_labels_verbatim(self):
        generation = self.seed()
        events = e2e_events()
        self.edit("ingest", {"events": events[:2]}, "gx-batch-historical")
        self.edit("ingest", {"events": events[2:]}, "gx-batch-new")
        published = self.edit("publish", {"expected_generation": generation, "revision": 1},
                              "gx-publish")

        result = self.catalog.search(VIEWER, E2E_QUERY)
        self.assertEqual(result["generation"], published["generation"])
        self.assertEqual([item["id"] for item in result["items"]], ["GX-EARLY", "GX-LATE"])
        self.assertEqual([item["rank"] for item in result["items"]], [1, 2])

        # Original entries are read back exactly as entered from the released
        # snapshot; normalization never rewrites stored data.
        with self.catalog.store.transaction() as db:
            snapshot = {key: body for key, _seq, body in
                        releases.materialized(db, published["generation"])}
        self.assertEqual(snapshot["GX-SHOW"]["genres"], ["Sci-Fi", "Coast"])
        self.assertEqual(snapshot["GX-EARLY"]["history"][0]["genres"],
                         ["ＳＣＩ－ＦＩ", "Ｃｏａｓｔ"])
        self.assertEqual(snapshot["GX-LATE"]["history"][0]["genres"], ["Sci-Fi", "Coast"])
        # Six seed records plus the three story records: nothing lost.
        self.assertEqual(len(snapshot), 9)

    def test_duty_hold_is_allocated_to_the_normalized_head(self):
        generation = self.seed()
        self.edit("ingest", {"events": e2e_events()}, "gx-ingest")
        published = self.edit("publish", {"expected_generation": generation, "revision": 1},
                              "gx-publish")
        outcome = self.edit("operate", {
            "command": "allocate_hold",
            "payload": {"screening": "GX-SHOW", "minute": 690, "reference": "desk-gx-1"},
            "expected_generation": published["generation"],
        }, "gx-hold")
        self.assertEqual(outcome["response"]["queue_id"], "GX-EARLY")
        self.assertEqual(outcome["response"]["member"], "gx-early")

    def test_failed_publish_switch_keeps_previous_version_and_no_half_state(self):
        generation = self.seed()
        self.edit("ingest", {"events": e2e_events()}, "ax-batches")
        published = self.edit("publish", {"expected_generation": generation, "revision": 1},
                              "ax-publish")

        # A new batch arrives after the release.
        self.edit("ingest", {"events": [
            {"id": "GX-EXTRA", "sequence": 1,
             "record": waiting_record("GX-EXTRA", "gx-extra", 680, ["Music", "Urban"],
                                      history_minute=675, window_from=200, window_until=800)},
        ]}, "ax-new-batch")

        original_build = releases.build

        def failing_build(db, release_generation, previous, rows):
            raise RuntimeError("simulated publication switch failure")

        releases.build = failing_build
        try:
            with self.assertRaises(RuntimeError):
                self.edit("publish", {"expected_generation": published["generation"], "revision": 1},
                          "ax-failed-switch")
        finally:
            releases.build = original_build

        self.assertEqual(self.catalog.status()["generation"], published["generation"])
        result = self.catalog.search(VIEWER, E2E_QUERY)
        self.assertEqual(result["generation"], published["generation"])
        self.assertEqual([item["id"] for item in result["items"]], ["GX-EARLY", "GX-LATE"])

        with self.catalog.store.transaction() as db:
            active = releases.active(db)
            self.assertEqual(active["generation"], published["generation"])
            self.assertEqual([row[0] for row in db.execute(
                "SELECT generation FROM releases ORDER BY generation")],
                [generation, published["generation"]])
            orphan_documents = db.execute(
                "SELECT COUNT(*) FROM release_documents WHERE generation NOT IN "
                "(SELECT generation FROM releases)").fetchone()[0]
            orphan_postings = db.execute(
                "SELECT COUNT(*) FROM postings WHERE generation NOT IN "
                "(SELECT generation FROM releases)").fetchone()[0]
            snapshot = releases.checked_snapshot(db, active)
        self.assertEqual(orphan_documents, 0)
        self.assertEqual(orphan_postings, 0)
        self.assertEqual(len(snapshot), 9)

        # The switch can be retried cleanly and then includes the late batch.
        recovered = self.edit("publish", {"expected_generation": published["generation"],
                                           "revision": 1}, "ax-retry")
        with self.catalog.store.transaction() as db:
            keys = {key for key, _seq, _body in releases.materialized(db, recovered["generation"])}
        self.assertIn("GX-EXTRA", keys)
        recovered_result = self.catalog.search(VIEWER, E2E_QUERY)
        self.assertEqual([item["id"] for item in recovered_result["items"]][:2],
                         ["GX-EARLY", "GX-LATE"])


class GenreHttpOrderTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="genre-http-")
        self.addCleanup(self.temporary.cleanup)
        self.catalog = CatalogService(Path(self.temporary.name) / "genre.sqlite3")
        self.publisher = Actor("genre-publisher", "publisher")
        generation = self.catalog.seed()["generation"]
        self.catalog.edit(self.publisher, "ingest", {"events": e2e_events()}, "http-genre-ingest")
        self.catalog.edit(self.publisher, "publish",
                          {"expected_generation": generation, "revision": 1},
                          "http-genre-publish")
        tokens = {VIEW_TOKEN: VIEWER, EDIT_TOKEN: Actor("genre-editor", "editor"),
                  PUBLISH_TOKEN: self.publisher}
        self.server = create_server(("127.0.0.1", 0), self.catalog, tokens)
        self.thread = Thread(target=self.server.serve_forever,
                             kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)

    def close_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)

    def post_search(self, query):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            connection.request("POST", "/v1/search", json.dumps({"query": query}),
                               {"Authorization": f"Bearer {VIEW_TOKEN}",
                                "Content-Type": "application/json"})
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_http_search_returns_order_and_ranks(self):
        status, body = self.post_search(E2E_QUERY)
        self.assertEqual(status, 200)
        self.assertEqual([item["id"] for item in body["items"]], ["GX-EARLY", "GX-LATE"])
        self.assertEqual([item["rank"] for item in body["items"]], [1, 2])
        self.assertEqual(body["generation"], 2)
