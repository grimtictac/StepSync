# StepSync

Keep your MP3 collection in sync between devices using a flash drive — with full audit trails of every operation.

## Overview

StepSync is a lightweight, cross-platform Python script that:

- **Copies** new MP3 files from a source directory to a destination directory
- **Updates** files that have changed (detected via MD5 checksum)
- **Skips** files that are already identical
- **Optionally deletes** destination files that have been removed from the source (`--delete`)
- **Logs everything** — both a human-readable text log and a structured JSON Lines audit file

No external dependencies. Requires Python 3.8 or later (available on Linux and Windows).

## Typical workflow

```
[Linux desktop]  →  flash drive  →  [Windows laptop]
   stepsync.py                        stepsync.py
```

### Step 1 — Linux desktop: copy to flash drive

```bash
python stepsync.py /home/user/Music /media/user/FLASHDRIVE/Music --log-dir /media/user/FLASHDRIVE/logs
```

### Step 2 — Windows laptop: apply the flash drive

```powershell
python stepsync.py E:\Music C:\Users\user\Music --log-dir E:\logs
```

## Usage

```
usage: stepsync.py [-h] [--dry-run] [--delete] [--log-dir LOG_DIR] [--verbose] source destination

positional arguments:
  source              Source directory containing MP3 files
  destination         Destination directory (e.g. flash drive)

options:
  -h, --help          show this help message and exit
  --dry-run           Preview changes without copying or deleting any files
  --delete            Delete destination files that no longer exist in the source
  --log-dir LOG_DIR   Directory for audit log files (default: current directory)
  --verbose, -v       Show verbose output including skipped files
```

### Examples

```bash
# Preview what would be copied/updated (no files are touched)
python stepsync.py --dry-run /home/user/Music /media/user/FLASHDRIVE/Music

# Sync and remove files from the destination that were deleted from the source
python stepsync.py --delete /home/user/Music /media/user/FLASHDRIVE/Music

# Write audit logs to a specific folder
python stepsync.py /home/user/Music /media/user/FLASHDRIVE/Music --log-dir ~/stepsync-logs
```

## Audit trail

Every run appends to two files in `--log-dir`:

| File | Description |
|------|-------------|
| `stepsync_audit.jsonl` | Structured JSON Lines — one record per event, machine-readable |
| `stepsync_audit.log` | Human-readable timestamped text log |

### Event types recorded

| Event | When |
|-------|------|
| `sync_start` | Beginning of a run, with source/destination/flags |
| `copy` | A new file was copied to the destination |
| `update` | A changed file was overwritten at the destination |
| `skip` | An identical file was left untouched |
| `delete` | A file was removed from the destination (with `--delete`) |
| `error` | Any file-level error |
| `sync_complete` | End of run with counts: copied, skipped, deleted, errors |

### Example JSONL entries

```json
{"timestamp": "2024-11-01T10:00:00+00:00", "event": "sync_start", "source": "/home/user/Music", "destination": "/media/user/FLASHDRIVE/Music", "dry_run": false, "delete": false}
{"timestamp": "2024-11-01T10:00:01+00:00", "event": "copy", "file": "Rock/bohemian_rhapsody.mp3", "source": "/home/user/Music/Rock/bohemian_rhapsody.mp3", "destination": "/media/user/FLASHDRIVE/Music/Rock/bohemian_rhapsody.mp3", "size_bytes": 9437184, "checksum": "d41d8cd98f00b204e9800998ecf8427e", "dry_run": false}
{"timestamp": "2024-11-01T10:00:05+00:00", "event": "skip", "file": "Pop/billie_jean.mp3", "reason": "unchanged", "checksum": "aae3ce53364d479fe92420b7705e09e7"}
{"timestamp": "2024-11-01T10:00:06+00:00", "event": "sync_complete", "copied": 5, "skipped": 47, "deleted": 0, "errors": 0}
```

## Running tests

```bash
python -m unittest tests.test_stepsync -v
```