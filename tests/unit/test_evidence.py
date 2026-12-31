"""Evidence-store tests: file layout, manifest integrity and explicit failures."""

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from device_studio.core.models import ObservationReport
from device_studio.observation.evidence import (
    EvidenceError,
    EvidenceStore,
    list_reports,
    load_events,
    load_report,
)


def _report(observation_id: str) -> ObservationReport:
    now = datetime.now(UTC)
    return ObservationReport(
        observation_id=observation_id,
        device_id="mock-nvr",
        status="completed",
        duration_seconds=1.0,
        started_at=now,
        finished_at=now,
        coverage=[],
        summary="test report",
        findings=[],
        artifacts=["ssh/system.log"],
    )


def test_manifest_hashes_cover_all_written_files(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path, "run-1", "mock-nvr")
    store.write_raw("ssh/system.log", b"hello\n")
    store.write_report(_report("run-1"))
    manifest = store.finalize()
    names = {entry["path"] for entry in manifest["files"]}
    assert names == {"ssh/system.log", "report.json", "report.md"}
    for entry in manifest["files"]:
        content = (store.run_dir / entry["path"]).read_bytes()
        assert entry["sha256"] == hashlib.sha256(content).hexdigest()
        assert entry["size_bytes"] == len(content)


def test_report_roundtrip_and_event_loading(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path, "run-2", "mock-nvr")
    store.write_report(_report("run-2"))
    store.finalize()
    loaded = load_report(tmp_path, "run-2")
    assert loaded.observation_id == "run-2"
    assert load_events(tmp_path, "run-2") == []
    assert [item.observation_id for item in list_reports(tmp_path)] == ["run-2"]


def test_store_creation_failure_is_explicit(tmp_path: Path) -> None:
    (tmp_path / "blocked").write_text("not a directory", encoding="utf-8")
    with pytest.raises(EvidenceError, match="cannot create run directory"):
        EvidenceStore(tmp_path, "blocked", "mock-nvr")


def test_write_failure_is_recorded_and_raised(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path, "run-3", "mock-nvr")
    (store.run_dir / "ssh").write_text("file blocks directory", encoding="utf-8")
    with pytest.raises(EvidenceError, match="failed to write ssh/system.log"):
        store.write_raw("ssh/system.log", b"data\n")
    assert store.errors and "ssh/system.log" in store.errors[0]


def test_load_report_missing_raises(tmp_path: Path) -> None:
    with pytest.raises(EvidenceError, match="not found"):
        load_report(tmp_path, "missing")


def test_write_raw_appends_bytes(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path, "run-4", "mock-nvr")
    store.write_raw("serial/raw.bin", b"\x00\xff")
    store.write_raw("serial/raw.bin", b"xy")
    assert (store.run_dir / "serial/raw.bin").read_bytes() == b"\x00\xffxy"


def test_incomplete_manifest_never_publishes_completed_report(tmp_path: Path) -> None:
    store = EvidenceStore(tmp_path, "run-5", "mock-nvr")
    store.write_report(_report("run-5"))
    (store.run_dir / "manifest.json.tmp").mkdir()
    with pytest.raises(EvidenceError, match="failed to write manifest"):
        store.finalize()
    assert not list_reports(tmp_path)
    with pytest.raises(EvidenceError, match="incomplete"):
        load_report(tmp_path, "run-5")
    with pytest.raises(EvidenceError, match="invalid observation ID"):
        load_report(tmp_path, "..")


@pytest.mark.parametrize(
    "defect",
    ["missing", "changed", "extra", "symlink", "bad-path", "duplicate", "wrong-id", "invalid"],
)
def test_verification_refuses_invalid_evidence_and_preserves_zip(
    tmp_path: Path, defect: str
) -> None:
    import json

    from device_studio.observation.evidence import export_evidence, verify_evidence

    store = EvidenceStore(tmp_path, "run-verify", "mock-nvr")
    store.write_raw("ssh/system.log", b"initial")
    store.write_report(_report(store.observation_id))
    manifest = store.finalize()
    archive = export_evidence(tmp_path, store.observation_id)
    previous = archive.read_bytes()
    data = store.run_dir / "ssh/system.log"
    if defect == "missing":
        data.unlink()
    elif defect == "changed":
        data.write_bytes(b"changed")
    elif defect == "extra":
        (store.run_dir / "unlisted.txt").write_text("unexpected")
    elif defect == "symlink":
        data.unlink()
        target = tmp_path / "external"
        target.write_bytes(b"initial")
        try:
            data.symlink_to(target)
        except OSError:
            pytest.skip("symlinks unavailable on this host")
    else:
        if defect == "bad-path":
            manifest["files"][0]["path"] = "../file"
        elif defect == "duplicate":
            manifest["files"].append(manifest["files"][0])
        elif defect == "wrong-id":
            manifest["observation_id"] = "another-id"
        else:
            manifest["files"][0]["sha256"] = "invalid"
        (store.run_dir / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(EvidenceError):
        verify_evidence(tmp_path, store.observation_id)
    with pytest.raises(EvidenceError):
        export_evidence(tmp_path, store.observation_id)
    assert archive.read_bytes() == previous
    assert not list(tmp_path.glob("*.zip.tmp"))


def test_verify_large_file_by_chunks(tmp_path: Path) -> None:
    from device_studio.observation.evidence import verify_evidence

    store = EvidenceStore(tmp_path, "run-large", "mock-nvr")
    store.write_raw("ssh/system.log", b"line\n" * 500000)
    store.write_report(_report(store.observation_id))
    store.finalize()
    result = verify_evidence(tmp_path, store.observation_id)
    assert {item.path: item.size_bytes for item in result.files}["ssh/system.log"] == 2500000
