"""Tests for StepSync."""

import json
import logging
import tempfile
import unittest
from pathlib import Path

from stepsync import (
    AuditLog,
    compute_checksum,
    find_mp3s,
    sync_files,
    setup_logging,
    main,
)


def _make_file(path: Path, content: bytes = b"fake mp3 data") -> Path:
    """Create a file with the given content and return its path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def _read_audit(audit_path: Path) -> list:
    """Parse a JSON Lines audit file into a list of dicts."""
    if not audit_path.exists():
        return []
    lines = audit_path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


class TestComputeChecksum(unittest.TestCase):
    def test_same_content_same_checksum(self):
        with tempfile.TemporaryDirectory() as tmp:
            f1 = _make_file(Path(tmp) / "a.mp3", b"hello")
            f2 = _make_file(Path(tmp) / "b.mp3", b"hello")
            self.assertEqual(compute_checksum(f1), compute_checksum(f2))

    def test_different_content_different_checksum(self):
        with tempfile.TemporaryDirectory() as tmp:
            f1 = _make_file(Path(tmp) / "a.mp3", b"hello")
            f2 = _make_file(Path(tmp) / "b.mp3", b"world")
            self.assertNotEqual(compute_checksum(f1), compute_checksum(f2))

    def test_sha256_algorithm(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = _make_file(Path(tmp) / "a.mp3", b"data")
            checksum = compute_checksum(f, algorithm="sha256")
            self.assertEqual(len(checksum), 64)  # sha256 hex digest is 64 chars


class TestFindMp3s(unittest.TestCase):
    def test_finds_mp3_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _make_file(base / "a.mp3")
            _make_file(base / "subdir" / "b.mp3")
            _make_file(base / "notes.txt")
            results = find_mp3s(base)
            names = [p.name for p in results]
            self.assertIn("a.mp3", names)
            self.assertIn("b.mp3", names)
            self.assertNotIn("notes.txt", names)

    def test_case_insensitive_extension(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _make_file(base / "track.MP3")
            results = find_mp3s(base)
            self.assertEqual(len(results), 1)

    def test_empty_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(find_mp3s(Path(tmp)), [])

    def test_returns_sorted(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            _make_file(base / "c.mp3")
            _make_file(base / "a.mp3")
            _make_file(base / "b.mp3")
            results = find_mp3s(base)
            names = [p.name for p in results]
            self.assertEqual(names, sorted(names))


class TestAuditLog(unittest.TestCase):
    def test_records_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            audit_path = Path(tmp) / "audit.jsonl"
            audit = AuditLog(audit_path)
            audit.record("copy", file="song.mp3", size_bytes=1024)

            entries = _read_audit(audit_path)
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["event"], "copy")
            self.assertEqual(entries[0]["file"], "song.mp3")
            self.assertEqual(entries[0]["size_bytes"], 1024)
            self.assertIn("timestamp", entries[0])

    def test_appends_multiple_events(self):
        with tempfile.TemporaryDirectory() as tmp:
            audit_path = Path(tmp) / "audit.jsonl"
            audit = AuditLog(audit_path)
            audit.record("copy", file="a.mp3")
            audit.record("skip", file="b.mp3")
            audit.record("error", file="c.mp3", message="permission denied")

            entries = _read_audit(audit_path)
            self.assertEqual(len(entries), 3)
            self.assertEqual([e["event"] for e in entries], ["copy", "skip", "error"])

    def test_creates_parent_directories(self):
        with tempfile.TemporaryDirectory() as tmp:
            audit_path = Path(tmp) / "nested" / "deep" / "audit.jsonl"
            audit = AuditLog(audit_path)
            audit.record("test_event")
            self.assertTrue(audit_path.exists())


class TestSyncFiles(unittest.TestCase):
    def _make_logger(self) -> logging.Logger:
        logger = logging.getLogger(f"test_{id(self)}")
        logger.addHandler(logging.NullHandler())
        return logger

    def _make_audit(self, tmp: str) -> tuple:
        audit_path = Path(tmp) / "audit.jsonl"
        return AuditLog(audit_path), audit_path

    # ------------------------------------------------------------------
    # Copy new file
    # ------------------------------------------------------------------
    def test_copies_new_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            dst = Path(tmp) / "dst"
            _make_file(src / "track.mp3", b"audio data")

            audit, audit_path = self._make_audit(tmp)
            stats = sync_files(src, dst, audit, self._make_logger())

            self.assertEqual(stats["copied"], 1)
            self.assertEqual(stats["skipped"], 0)
            self.assertEqual(stats["errors"], 0)
            self.assertTrue((dst / "track.mp3").exists())

            entries = _read_audit(audit_path)
            events = [e["event"] for e in entries]
            self.assertIn("copy", events)

    def test_preserves_subdirectory_structure(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            dst = Path(tmp) / "dst"
            _make_file(src / "Rock" / "song.mp3", b"data")

            audit, _ = self._make_audit(tmp)
            sync_files(src, dst, audit, self._make_logger())

            self.assertTrue((dst / "Rock" / "song.mp3").exists())

    # ------------------------------------------------------------------
    # Skip unchanged file
    # ------------------------------------------------------------------
    def test_skips_unchanged_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            dst = Path(tmp) / "dst"
            content = b"same audio data"
            _make_file(src / "track.mp3", content)
            _make_file(dst / "track.mp3", content)  # identical copy already there

            audit, audit_path = self._make_audit(tmp)
            stats = sync_files(src, dst, audit, self._make_logger())

            self.assertEqual(stats["copied"], 0)
            self.assertEqual(stats["skipped"], 1)
            entries = _read_audit(audit_path)
            skip_events = [e for e in entries if e["event"] == "skip"]
            self.assertEqual(len(skip_events), 1)
            self.assertEqual(skip_events[0]["reason"], "unchanged")

    # ------------------------------------------------------------------
    # Update changed file
    # ------------------------------------------------------------------
    def test_updates_changed_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            dst = Path(tmp) / "dst"
            _make_file(src / "track.mp3", b"new audio data")
            _make_file(dst / "track.mp3", b"old audio data")

            audit, audit_path = self._make_audit(tmp)
            stats = sync_files(src, dst, audit, self._make_logger())

            self.assertEqual(stats["copied"], 1)
            self.assertEqual((dst / "track.mp3").read_bytes(), b"new audio data")

            entries = _read_audit(audit_path)
            update_events = [e for e in entries if e["event"] == "update"]
            self.assertEqual(len(update_events), 1)

    # ------------------------------------------------------------------
    # Dry run
    # ------------------------------------------------------------------
    def test_dry_run_does_not_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            dst = Path(tmp) / "dst"
            _make_file(src / "track.mp3", b"data")

            audit, audit_path = self._make_audit(tmp)
            stats = sync_files(src, dst, audit, self._make_logger(), dry_run=True)

            self.assertEqual(stats["copied"], 1)
            self.assertFalse((dst / "track.mp3").exists())

            entries = _read_audit(audit_path)
            copy_events = [e for e in entries if e["event"] == "copy"]
            self.assertTrue(copy_events[0]["dry_run"])

    def test_dry_run_does_not_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            dst = Path(tmp) / "dst"
            _make_file(src / "keep.mp3", b"data")
            _make_file(dst / "keep.mp3", b"data")
            _make_file(dst / "orphan.mp3", b"should stay")  # not in source

            audit, _ = self._make_audit(tmp)
            sync_files(src, dst, audit, self._make_logger(), dry_run=True, delete=True)

            self.assertTrue((dst / "orphan.mp3").exists())

    # ------------------------------------------------------------------
    # Delete
    # ------------------------------------------------------------------
    def test_delete_removes_orphan_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            dst = Path(tmp) / "dst"
            _make_file(src / "keep.mp3", b"data")
            _make_file(dst / "keep.mp3", b"data")
            _make_file(dst / "orphan.mp3", b"remove me")

            audit, audit_path = self._make_audit(tmp)
            stats = sync_files(src, dst, audit, self._make_logger(), delete=True)

            self.assertEqual(stats["deleted"], 1)
            self.assertFalse((dst / "orphan.mp3").exists())

            entries = _read_audit(audit_path)
            delete_events = [e for e in entries if e["event"] == "delete"]
            self.assertEqual(len(delete_events), 1)

    # ------------------------------------------------------------------
    # Error handling
    # ------------------------------------------------------------------
    def test_missing_source_records_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "nonexistent"
            dst = Path(tmp) / "dst"

            audit, audit_path = self._make_audit(tmp)
            stats = sync_files(src, dst, audit, self._make_logger())

            self.assertEqual(stats["errors"], 0)  # counted via audit error event
            entries = _read_audit(audit_path)
            error_events = [e for e in entries if e["event"] == "error"]
            self.assertEqual(len(error_events), 1)
            self.assertIn("does not exist", error_events[0]["message"])

    # ------------------------------------------------------------------
    # Audit trail completeness
    # ------------------------------------------------------------------
    def test_audit_always_starts_and_ends(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            dst = Path(tmp) / "dst"
            _make_file(src / "a.mp3", b"data")

            audit, audit_path = self._make_audit(tmp)
            sync_files(src, dst, audit, self._make_logger())

            entries = _read_audit(audit_path)
            events = [e["event"] for e in entries]
            self.assertEqual(events[0], "sync_start")
            self.assertEqual(events[-1], "sync_complete")

    def test_audit_sync_complete_has_stats(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            dst = Path(tmp) / "dst"
            content = b"unchanged"
            _make_file(src / "a.mp3", content)
            _make_file(dst / "a.mp3", content)
            _make_file(src / "b.mp3", b"new file")

            audit, audit_path = self._make_audit(tmp)
            sync_files(src, dst, audit, self._make_logger())

            entries = _read_audit(audit_path)
            complete = next(e for e in entries if e["event"] == "sync_complete")
            self.assertEqual(complete["copied"], 1)
            self.assertEqual(complete["skipped"], 1)
            self.assertEqual(complete["deleted"], 0)
            self.assertEqual(complete["errors"], 0)


class TestSetupLogging(unittest.TestCase):
    def test_creates_log_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = Path(tmp) / "logs"
            logger = setup_logging(log_dir)
            logger.info("test message")
            # close handlers so the file is flushed
            for h in logger.handlers[:]:
                h.close()
                logger.removeHandler(h)
            log_file = log_dir / "stepsync_audit.log"
            self.assertTrue(log_file.exists())
            self.assertIn("test message", log_file.read_text())


class TestMain(unittest.TestCase):
    def test_main_exit_zero_on_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            dst = Path(tmp) / "dst"
            _make_file(src / "track.mp3", b"data")
            ret = main([str(src), str(dst), "--log-dir", tmp])
            self.assertEqual(ret, 0)

    def test_main_copies_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            dst = Path(tmp) / "dst"
            _make_file(src / "track.mp3", b"data")
            main([str(src), str(dst), "--log-dir", tmp])
            self.assertTrue((dst / "track.mp3").exists())

    def test_main_dry_run_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            dst = Path(tmp) / "dst"
            _make_file(src / "track.mp3", b"data")
            main(["--dry-run", str(src), str(dst), "--log-dir", tmp])
            self.assertFalse((dst / "track.mp3").exists())

    def test_main_creates_audit_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            dst = Path(tmp) / "dst"
            _make_file(src / "track.mp3", b"data")
            main([str(src), str(dst), "--log-dir", tmp])
            self.assertTrue((Path(tmp) / "stepsync_audit.jsonl").exists())
            self.assertTrue((Path(tmp) / "stepsync_audit.log").exists())


if __name__ == "__main__":
    unittest.main()
