#!/usr/bin/env python3
"""Query replay performance check for the waitlist service.

Seeds a temporary SQLite catalog with ``--records`` viewing/catalog records
(default 5000), publishes one release, then replays ``--queries`` search
requests (default 200) through ``CatalogService.search`` and reports latency
percentiles. The task acceptance threshold is p95 <= 120 ms.

Example:
    python3 benchmarks/query_replay.py
    python3 benchmarks/query_replay.py --records 5000 --queries 200 --sla-ms 120
"""

import argparse
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.access import Actor  # noqa: E402
from app.service import CatalogService  # noqa: E402

VARIANT_FAMILIES = [
    ["Sci-Fi", "SCI-FI", "sci-fi", "ＳＣＩ－ＦＩ", "ｓｃｉ－ｆｉ", "Sci－Fi"],
    ["Documentary", "DOCUMENTARY", "documentary", "Ｄｏｃｕｍｅｎｔａｒｙ"],
    ["Music", "MUSIC", "music", "ＭＵＳＩＣ"],
    ["Urban", "URBAN", "urban", "Ｕｒｂａｎ"],
    ["Coast", "COAST", "coast", "Ｃｏａｓｔ"],
    ["Animation", "ANIMATION", "animation", "Ａｎｉｍａｔｉｏｎ"],
    ["Drama", "DRAMA", "drama", "Ｄｒａｍａ"],
]
FAMILY_BY_CANONICAL = {family[0].casefold(): family for family in VARIANT_FAMILIES}
GENRE_GROUPS = [
    ["Sci-Fi", "Coast"], ["Documentary", "Coast"], ["Music", "Urban"],
    ["Animation", "Music"], ["Drama", "Urban"], ["Sci-Fi", "Animation"],
    ["Documentary", "Drama"], ["Music", "Drama"],
]
FILMS = ["film-a", "film-b", "film-c", "film-d", "film-e", "film-f"]


def percentile(sorted_values, percent):
    if not sorted_values:
        return 0.0
    position = (len(sorted_values) - 1) * percent / 100
    low = int(position)
    high = min(low + 1, len(sorted_values) - 1)
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (position - low)


def build_events(total_records, n_screenings=12):
    """Return ingest events and ``(screening_id, start_minute)`` pairs."""
    n_waiting = max(0, total_records - n_screenings)
    state = 20261208

    def rnd():
        nonlocal state
        state = (state * 1103515245 + 12345) & 0x7FFFFFFF
        return state

    def variant(canonical):
        family = FAMILY_BY_CANONICAL.get(canonical.casefold(), [canonical])
        return family[rnd() % len(family)]

    events = []
    screenings = []
    for s in range(n_screenings):
        start = 600 + s * 10
        genres = [variant(label) for label in GENRE_GROUPS[s % len(GENRE_GROUPS)]]
        sid = f"WT-BS{s:02d}"
        screenings.append((sid, start))
        events.append({"id": sid, "sequence": 1, "record": {
            "id": sid, "kind": "screening", "film": f"film-s{s % len(FILMS)}",
            "title": f"bench screening {s}", "genres": genres,
            "start": start, "seats": 500, "accessible": 200}})

    for i in range(n_waiting):
        sid, start = screenings[i % n_screenings]
        joined = 200 + (i * 7) % 380
        genres = [variant(label) for label in GENRE_GROUPS[i % len(GENRE_GROUPS)][:2]]
        history = []
        for h in range(i % 4):
            hgenres = [variant(label) for label in GENRE_GROUPS[(i + h) % len(GENRE_GROUPS)][:2]]
            history.append({"film": FILMS[(i + h) % len(FILMS)], "genres": hgenres,
                            "minute": max(0, joined - 30 - h * 40)})
        wid = f"WT-BQ{i:05d}"
        events.append({"id": wid, "sequence": 1, "record": {
            "id": wid, "kind": "waiting", "member": f"bench-member-{i:05d}",
            "joined": joined, "size": 1 + (i % 2),
            "access": 1 if i % 3 == 0 else 0,
            "from": 100, "until": start + 60, "history": history}})
    return events, screenings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", type=int, default=5000)
    parser.add_argument("--queries", type=int, default=200)
    parser.add_argument("--sla-ms", type=float, default=120.0)
    parser.add_argument("--batch-size", type=int, default=1000)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="wt-query-replay-") as folder:
        service = CatalogService(Path(folder) / "replay.sqlite3")
        publisher = Actor("replay-publisher", "publisher")
        viewer = Actor("replay-viewer", "viewer")
        generation = service.seed()["generation"]

        events, screenings = build_events(args.records)
        for offset in range(0, len(events), args.batch_size):
            service.edit(publisher, "ingest",
                         {"events": events[offset:offset + args.batch_size]},
                         f"replay-ingest-{offset}")
        released = service.edit(publisher, "publish",
                                {"expected_generation": generation, "revision": 1},
                                "replay-publish")

        queries = [
            {"screening": screenings[q % len(screenings)][0],
             "minute": screenings[q % len(screenings)][1] - (10 + (q * 13) % 80)}
            for q in range(args.queries)
        ]
        for query in queries[:min(5, len(queries))]:
            service.search(viewer, query)

        latencies = []
        for query in queries:
            started = time.perf_counter()
            service.search(viewer, query)
            latencies.append((time.perf_counter() - started) * 1000)

    ordered = sorted(latencies)
    p95 = percentile(ordered, 95)
    print(f"records={args.records} queries={args.queries} generation={released['generation']}")
    print(f"mean={statistics.mean(latencies):.2f}ms p50={percentile(ordered, 50):.2f}ms "
          f"p90={percentile(ordered, 90):.2f}ms p95={p95:.2f}ms "
          f"p99={percentile(ordered, 99):.2f}ms max={ordered[-1]:.2f}ms")
    print(f"SLA p95 <= {args.sla_ms:g}ms: {'PASS' if p95 <= args.sla_ms else 'FAIL'}")
    return 0 if p95 <= args.sla_ms else 1


if __name__ == "__main__":
    raise SystemExit(main())
