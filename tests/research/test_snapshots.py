from copy import deepcopy
import json

import pytest

from dobar_quant.data import DataError, synthetic_bars, synthetic_calendar
from dobar_quant.research import SnapshotStore


def metadata():
    calendar = synthetic_calendar()
    return {"source_commit": "fixture-source-v1", "calendar_version": calendar.version,
            "calendar_source": calendar.source, "description": "Invented test observations"}


def test_content_addressed_roundtrip_and_duckdb_summary(tmp_path):
    bars = synthetic_bars(count=110)
    store = SnapshotStore(tmp_path)
    first = store.write(bars, metadata())
    assert store.read(first["snapshot_id"]) == bars
    assert store.write(deepcopy(bars), metadata()) == first
    assert store.summary(first["snapshot_id"])["symbols"][0]["bars"] == 110
    assert store.summary(first["snapshot_id"])["provenance_verified"] is True
    assert len(store.list()) == 1


def test_revision_creates_new_immutable_snapshot(tmp_path):
    bars = synthetic_bars(count=3)
    store = SnapshotStore(tmp_path)
    first = store.write(bars, metadata())
    original_bytes = (tmp_path / first["snapshot_id"] / "bars.parquet").read_bytes()
    revised = deepcopy(bars)
    revised[-1]["revision_id"] = "provider-correction-1"
    revised[-1]["volume"] += 50
    second = store.write(revised, metadata())
    assert first["snapshot_id"] != second["snapshot_id"]
    assert store.read(first["snapshot_id"]) == bars
    assert (tmp_path / first["snapshot_id"] / "bars.parquet").read_bytes() == original_bytes


def test_corruption_rejected_before_parquet_or_query(tmp_path, monkeypatch):
    import pyarrow.parquet as pq
    import duckdb

    store = SnapshotStore(tmp_path)
    snapshot_id = store.write(synthetic_bars(count=2), metadata())["snapshot_id"]
    path = tmp_path / snapshot_id / "bars.parquet"
    path.chmod(0o644)
    path.write_bytes(path.read_bytes() + b"corruption")

    def forbidden(*args, **kwargs):
        pytest.fail("Unverified bytes reached the parser or SQL engine")

    monkeypatch.setattr(pq, "read_table", forbidden)
    monkeypatch.setattr(duckdb, "connect", forbidden)
    with pytest.raises(DataError, match="SNAPSHOT_INTEGRITY"):
        store.summary(snapshot_id)


def test_manifest_identity_and_path_integrity(tmp_path):
    store = SnapshotStore(tmp_path)
    snapshot_id = store.write(synthetic_bars(count=2), metadata())["snapshot_id"]
    path = tmp_path / snapshot_id / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["metadata"]["source_commit"] = "altered"
    path.chmod(0o644)
    path.write_text(json.dumps(manifest))
    with pytest.raises(DataError, match="SNAPSHOT_INTEGRITY"):
        store.read(snapshot_id)
    with pytest.raises(DataError, match="INVALID_SNAPSHOT_ID"):
        store.read("../../outside")
    external = tmp_path / "external"
    external.mkdir()
    (tmp_path / ("a" * 64)).symlink_to(external, target_is_directory=True)
    with pytest.raises(DataError, match="SNAPSHOT_INTEGRITY"):
        store.read("a" * 64)


def test_user_text_stays_data_in_fixed_query(tmp_path):
    bars = synthetic_bars(symbol="x'; SELECT * FROM read_csv('/secret'); --", count=2)
    data = metadata()
    data["description"] = "ATTACH '/secret' AS secrets; INSTALL httpfs;"
    store = SnapshotStore(tmp_path)
    snapshot_id = store.write(bars, data)["snapshot_id"]
    assert store.summary(snapshot_id)["symbols"][0]["symbol"] == bars[0]["symbol"]
    with pytest.raises(DataError, match="MISSING_PROVENANCE"):
        store.write(bars, {})
