"""Content-addressed immutable Parquet snapshots; fixed DuckDB summary queries."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from typing import Any, Mapping, Sequence

from dobar_quant.data import DataError, utc, validate_bar


def canonical_json(value: Any) -> bytes:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise DataError("INVALID_JSON", "Metadata must be finite JSON data") from exc


def digest(value: Any) -> str:
    return sha256(canonical_json(value)).hexdigest()


class SnapshotStore:
    """A dataset is never overwritten. Every read verifies bytes and identity."""
    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()

    def _directory(self, snapshot_id: str) -> Path:
        if not isinstance(snapshot_id, str) or not re.fullmatch(r"[0-9a-f]{64}", snapshot_id):
            raise DataError("INVALID_SNAPSHOT_ID", "Expected content SHA-256")
        path = self.root / snapshot_id
        if path.is_symlink():
            raise DataError("SNAPSHOT_INTEGRITY", "Snapshot directory may not be a symlink")
        return path

    def write(self, bars: Sequence[Mapping[str, Any]], metadata: Mapping[str, Any]) -> dict[str, Any]:
        if not 0 < len(bars) <= 100000:
            raise DataError("DATASET_SIZE", "Snapshot requires 1..100000 bars")
        for field in ("source_commit", "calendar_version", "calendar_source", "description"):
            if not isinstance(metadata.get(field), str) or not metadata[field]:
                raise DataError("MISSING_PROVENANCE", f"Snapshot metadata requires {field}")
        clean = [validate_bar(bar) for bar in bars]
        seen = set()
        for bar in clean:
            key = (bar["symbol"], bar["start"], bar["source"], bar["revision_id"])
            if key in seen:
                raise DataError("DUPLICATE_BAR", "Snapshot contains duplicate observed revisions")
            seen.add(key)
        clean.sort(key=lambda bar: (utc(bar["available_at"]), bar["symbol"], bar["bar_id"]))
        meta = json.loads(canonical_json(dict(metadata)))
        data_hash = digest(clean)
        snapshot_id = digest({"schema_version": "1", "data_hash": data_hash, "metadata": meta})
        target = self._directory(snapshot_id)
        if target.exists():
            self.read(snapshot_id)
            return json.loads((target / "manifest.json").read_text())
        try:
            import pyarrow as pa
            import pyarrow.parquet as pq
        except ImportError as exc:
            raise DataError("RESEARCH_DEPENDENCY_MISSING", "Install the locked research extra (pyarrow)") from exc
        self.root.mkdir(parents=True, exist_ok=True)
        temp = Path(tempfile.mkdtemp(prefix=".snapshot-", dir=self.root))
        try:
            parquet = temp / "bars.parquet"
            records = [{"symbol": row["symbol"], "start": row["start"], "end": row["end"],
                        "volume": row["volume"], "bar_json": canonical_json(row).decode("utf-8")}
                       for row in clean]
            pq.write_table(pa.Table.from_pylist(records), parquet, compression="zstd")
            manifest = {"schema_version": "1", "snapshot_id": snapshot_id,
                        "data_hash": data_hash, "parquet_sha256": sha256(parquet.read_bytes()).hexdigest(),
                        "row_count": len(clean), "symbols": sorted({b['symbol'] for b in clean}),
                        "feeds": sorted({b['feed'] for b in clean}),
                        "adjustments": sorted({b['adjustment'] for b in clean}), "metadata": meta}
            (temp / "manifest.json").write_bytes(canonical_json(manifest) + b"\n")
            for path in temp.iterdir():
                with path.open("rb") as stream:
                    os.fsync(stream.fileno())
                path.chmod(0o444)
            try:
                temp.rename(target)
            except FileExistsError:
                self.read(snapshot_id)
            # Treat immutable bytes/hash verification as the contract, not chmod
            # protection against a privileged filesystem writer.
            return manifest
        finally:
            if temp.exists():
                shutil.rmtree(temp)

    def read(self, snapshot_id: str) -> list[dict[str, Any]]:
        path = self._directory(snapshot_id)
        manifest_path, parquet = path / "manifest.json", path / "bars.parquet"
        if manifest_path.is_symlink() or parquet.is_symlink():
            raise DataError("SNAPSHOT_INTEGRITY", "Snapshot files may not be symlinks")
        try:
            manifest = json.loads(manifest_path.read_text())
            raw = parquet.read_bytes()
        except (OSError, ValueError) as exc:
            raise DataError("SNAPSHOT_INTEGRITY", "Missing or invalid snapshot") from exc
        if sha256(raw).hexdigest() != manifest.get("parquet_sha256"):
            raise DataError("SNAPSHOT_INTEGRITY", "Parquet checksum mismatch before loading")
        expected_id = digest({"schema_version": "1", "data_hash": manifest.get("data_hash"),
                              "metadata": manifest.get("metadata")})
        if manifest.get("schema_version") != "1" or manifest.get("snapshot_id") != snapshot_id or expected_id != snapshot_id:
            raise DataError("SNAPSHOT_INTEGRITY", "Manifest identity mismatch")
        try:
            import pyarrow as pa
            import pyarrow.parquet as pq
            records = pq.read_table(pa.BufferReader(raw)).to_pylist()
            rows = [json.loads(record["bar_json"]) for record in records]
            for record, row in zip(records, rows):
                if any(record[key] != row[key] for key in ("symbol", "start", "end", "volume")):
                    raise ValueError("Column/payload mismatch")
        except ImportError as exc:
            raise DataError("RESEARCH_DEPENDENCY_MISSING", "Locked pyarrow is required") from exc
        except Exception as exc:
            raise DataError("SNAPSHOT_INTEGRITY", "Malformed Parquet") from exc
        if len(rows) != manifest.get("row_count") or digest(rows) != manifest.get("data_hash"):
            raise DataError("SNAPSHOT_INTEGRITY", "Dataset hash/row count mismatch")
        for row in rows:
            validate_bar(row)
        return rows

    def summary(self, snapshot_id: str) -> dict[str, Any]:
        # Verify first and register the in-memory relation. User text never
        # becomes SQL, a file path, a glob or a DuckDB extension request.
        rows = self.read(snapshot_id)
        try:
            import duckdb
            import pyarrow as pa
        except ImportError as exc:
            raise DataError("RESEARCH_DEPENDENCY_MISSING", "Locked duckdb and pyarrow are required") from exc
        connection = duckdb.connect(":memory:", config={"enable_external_access": "false"})
        try:
            connection.register("verified_bars", pa.Table.from_pylist(rows))
            values = connection.execute('SELECT symbol, count(*) AS bars, min("start"), max("end"), sum(volume) FROM verified_bars GROUP BY symbol ORDER BY symbol').fetchall()
            return {"snapshot_id": snapshot_id, "row_count": len(rows), "provenance_verified": True,
                    "symbols": [{"symbol": r[0], "bars": r[1], "first_start": r[2],
                                 "last_end": r[3], "observed_volume": str(r[4])} for r in values]}
        finally:
            connection.close()

    def list(self, limit: int = 100) -> list[dict[str, Any]]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 0 <= limit <= 100:
            raise DataError("INVALID_LIMIT", "Snapshot list limit must be 0..100")
        if not self.root.exists():
            return []
        ids = sorted(p.name for p in self.root.iterdir() if re.fullmatch(r"[0-9a-f]{64}", p.name))
        return [self.summary(snapshot_id) for snapshot_id in ids[:limit]]
