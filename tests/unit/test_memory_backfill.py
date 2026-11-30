"""Phase 3 / P3.7 - semantic memory backfill + provider-neutral embedder."""
from __future__ import annotations

import pytest

from core import vectors

pytestmark = pytest.mark.unit


@pytest.fixture
def db(tmp_path):
    vectors.connect(tmp_path / "v.sqlite")
    calls = []

    def fake(text):
        calls.append(text)
        return [0.1] * vectors._EMBED_DIM
    vectors.set_embedder(fake)
    yield calls
    vectors.set_embedder(None)


def test_backfill_indexes_only_missing_entries_with_a_bound(db):
    mem = {"preferences": {"coffee": {"value": "black"}, "city": {"value": "Dhaka"}},
           "notes": {"a": {"value": "x"}, "empty": {"value": ""}}, "sessions": ["not a dict"]}
    out = vectors.backfill_from_memory(mem, limit=2)
    assert out == {"indexed": 2, "remaining": 1}
    out = vectors.backfill_from_memory(mem, limit=50)
    assert out == {"indexed": 1, "remaining": 0}
    assert vectors.backfill_from_memory(mem) == {"indexed": 0, "remaining": 0}   # idempotent
    assert len(db) == 3 and vectors.has("memory", "preferences/coffee")


def test_embedder_seam_failure_keeps_text_only_rows(db):
    vectors.set_embedder(lambda t: (_ for _ in ()).throw(RuntimeError("offline")))
    rid = vectors.add("memory", "x: y", source_id="x/y")
    # stored text-only for substring search, but NOT counted as indexed, so
    # the backfill embeds it on a later pass (Phase 3 review M1)
    assert rid > 0 and not vectors.has("memory", "x/y")


def test_backfill_is_registered_as_maintenance():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[2] / "main.py").read_text(encoding="utf-8")
    assert "agent_vectors.backfill_from_memory(load_memory(), limit=50)" in src
