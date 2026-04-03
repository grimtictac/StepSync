#!/usr/bin/env python3
"""StepSync - Sync MP3 files between devices via flash drive with full audit trails."""

import argparse
import hashlib
import json
import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path

LOG_FILENAME = "stepsync_audit.log"
AUDIT_FILENAME = "stepsync_audit.jsonl"
SUPPORTED_EXTENSIONS = {".mp3"}


def compute_checksum(filepath: Path, algorithm: str = "md5") -> str:
    """Compute a hex-digest checksum of a file."""
    h = hashlib.new(algorithm)
    with filepath.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def setup_logging(log_dir: Path, verbose: bool = False) -> logging.Logger:
    """Set up a logger that writes to both the console and a rotating text file."""
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / LOG_FILENAME

    logger = logging.getLogger("stepsync")
    logger.setLevel(logging.DEBUG)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")

    ch = logging.StreamHandler()
    ch.setLevel(logging.DEBUG if verbose else logging.INFO)
    ch.setFormatter(fmt)

    fh = logging.FileHandler(log_path, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)

    logger.addHandler(ch)
    logger.addHandler(fh)
    return logger


class AuditLog:
    """Append-only JSON Lines audit log for full operation history."""

    def __init__(self, audit_path: Path) -> None:
        self.audit_path = audit_path
        audit_path.parent.mkdir(parents=True, exist_ok=True)

    def record(self, event: str, **kwargs: object) -> None:
        """Append one structured event entry to the audit log."""
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event": event,
            **kwargs,
        }
        with self.audit_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")


def find_mp3s(directory: Path) -> list:
    """Return a sorted list of all MP3 files found recursively under *directory*."""
    return sorted(
        p
        for p in directory.rglob("*")
        if p.suffix.lower() in SUPPORTED_EXTENSIONS and p.is_file()
    )


def sync_files(
    source: Path,
    destination: Path,
    audit: AuditLog,
    logger: logging.Logger,
    dry_run: bool = False,
    delete: bool = False,
) -> dict:
    """Sync MP3 files from *source* to *destination*.

    Returns a dict with counts: ``copied``, ``skipped``, ``deleted``, ``errors``.
    """
    stats: dict = {"copied": 0, "skipped": 0, "deleted": 0, "errors": 0}

    audit.record(
        "sync_start",
        source=str(source),
        destination=str(destination),
        dry_run=dry_run,
        delete=delete,
    )
    logger.info("Starting sync: %s -> %s", source, destination)

    if not source.exists():
        msg = f"Source directory does not exist: {source}"
        logger.error(msg)
        audit.record("error", message=msg)
        audit.record("sync_complete", **stats)
        return stats

    source_files = find_mp3s(source)
    logger.info("Found %d MP3 file(s) in source", len(source_files))

    for src_file in source_files:
        rel_path = src_file.relative_to(source)
        dst_file = destination / rel_path

        try:
            src_checksum = compute_checksum(src_file)

            if dst_file.exists():
                dst_checksum = compute_checksum(dst_file)
                if src_checksum == dst_checksum:
                    logger.debug("Skip (unchanged): %s", rel_path)
                    audit.record(
                        "skip",
                        file=str(rel_path),
                        reason="unchanged",
                        checksum=src_checksum,
                    )
                    stats["skipped"] += 1
                    continue
                action = "update"
            else:
                action = "copy"

            file_size = src_file.stat().st_size
            if not dry_run:
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, dst_file)

            prefix = "[DRY RUN] " if dry_run else ""
            logger.info("%s%s: %s (%d bytes)", prefix, action.capitalize(), rel_path, file_size)
            audit.record(
                action,
                file=str(rel_path),
                source=str(src_file),
                destination=str(dst_file),
                size_bytes=file_size,
                checksum=src_checksum,
                dry_run=dry_run,
            )
            stats["copied"] += 1

        except Exception as exc:
            logger.error("Error processing %s: %s", rel_path, exc)
            audit.record("error", file=str(rel_path), message=str(exc))
            stats["errors"] += 1

    if delete:
        dst_files = find_mp3s(destination)
        for dst_file in dst_files:
            rel_path = dst_file.relative_to(destination)
            src_file = source / rel_path
            if not src_file.exists():
                try:
                    if not dry_run:
                        dst_file.unlink()
                    prefix = "[DRY RUN] " if dry_run else ""
                    logger.info("%sDelete: %s", prefix, rel_path)
                    audit.record(
                        "delete",
                        file=str(rel_path),
                        destination=str(dst_file),
                        dry_run=dry_run,
                    )
                    stats["deleted"] += 1
                except Exception as exc:
                    logger.error("Error deleting %s: %s", rel_path, exc)
                    audit.record("error", file=str(rel_path), message=str(exc))
                    stats["errors"] += 1

    audit.record("sync_complete", **stats)
    logger.info(
        "Sync complete: %d copied, %d skipped, %d deleted, %d errors",
        stats["copied"],
        stats["skipped"],
        stats["deleted"],
        stats["errors"],
    )
    return stats


def main(argv: list = None) -> int:
    parser = argparse.ArgumentParser(
        description="StepSync - Sync MP3 files between devices with full audit trails",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Linux: copy new/changed MP3s onto the flash drive
  python stepsync.py /home/user/Music /media/user/FLASHDRIVE/Music

  # Windows: apply the flash drive contents to the laptop
  python stepsync.py E:\\Music C:\\Users\\user\\Music

  # Preview what would change without touching any files
  python stepsync.py --dry-run /home/user/Music /media/user/FLASHDRIVE/Music

  # Also remove files on the destination that are gone from the source
  python stepsync.py --delete /home/user/Music /media/user/FLASHDRIVE/Music
""",
    )
    parser.add_argument("source", help="Source directory containing MP3 files")
    parser.add_argument("destination", help="Destination directory (e.g. flash drive)")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview changes without copying or deleting any files",
    )
    parser.add_argument(
        "--delete",
        action="store_true",
        help="Delete destination files that no longer exist in the source",
    )
    parser.add_argument(
        "--log-dir",
        default=".",
        help="Directory for audit log files (default: current directory)",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Show verbose output including skipped files",
    )

    args = parser.parse_args(argv)

    log_dir = Path(args.log_dir)
    logger = setup_logging(log_dir, verbose=args.verbose)
    audit = AuditLog(log_dir / AUDIT_FILENAME)

    stats = sync_files(
        source=Path(args.source),
        destination=Path(args.destination),
        audit=audit,
        logger=logger,
        dry_run=args.dry_run,
        delete=args.delete,
    )

    return 0 if stats["errors"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
