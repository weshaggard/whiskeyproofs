#!/usr/bin/env python3
"""Process discovered TTB IDs and write independent download and OCR results."""

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

from download_ttb_labels import download_ttb_labels
from extract_label_text import process_tracked_label
from label_state import STATE_FILE, load_state, save_state, valid_image


def hydrate_images(directory):
    """Restore only missing tracked attachments for an active label."""
    try:
        names = load_state(directory)["download"]["expected_images"]
    except ValueError as error:
        print(f"{directory.name}: {error}; no image inventory to hydrate")
        return
    missing = [(directory / name).as_posix() for name in names if not valid_image(directory, name)]
    if not missing:
        return
    tracked = subprocess.run(["git", "ls-files", "-z", "--", *missing],
                             check=True, capture_output=True, text=True, encoding="utf-8").stdout
    paths = [name for name in tracked.split("\0") if name]
    if paths:
        subprocess.run(["git", "restore", "--ignore-skip-worktree-bits", "--worktree", "--", *paths],
                       check=True)


def defer_download(directory):
    if not (directory / STATE_FILE).is_file():
        directory.mkdir(parents=True, exist_ok=True)
        save_state(directory, load_state(directory))


def process_ids(ids, labels_dir, hydrate=False):
    blocked = False
    for index, ttbid in enumerate(ids):
        directory = labels_dir / ttbid
        print(f"\n[{index + 1}/{len(ids)}] TTB ID {ttbid}", flush=True)
        if hydrate:
            hydrate_images(directory)
        if blocked:
            defer_download(directory)
            yield ttbid, {"download": "deferred", "ocr": "deferred"}
            continue

        download = download_ttb_labels(ttbid, labels_dir)
        ocr = "deferred"
        if download in {"success", "skipped"}:
            if not (directory / STATE_FILE).exists():
                # Materialize legacy state before attempting OCR.
                save_state(directory, load_state(directory))
            ocr = process_tracked_label(directory)
        elif download == "captcha":
            blocked = True
        yield ttbid, {"download": download, "ocr": ocr}
        if index < len(ids) - 1 and download != "skipped" and not blocked:
            time.sleep(1)


def batch_report(results):
    complete = {"success", "skipped"}
    return {
        "labels": results,
        "counts": {
            stage: {
                "succeeded": sum(record[stage] == "success" for record in results.values()),
                "skipped": sum(record[stage] == "skipped" for record in results.values()),
                "failed": sum(record[stage] in {"failed", "captcha"} for record in results.values()),
                "deferred": sum(record[stage] == "deferred" for record in results.values()),
            }
            for stage in ("download", "ocr")
        },
        "failed_ids": [ttbid for ttbid, record in results.items()
                       if any(status not in complete for status in record.values())],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--search-results", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--hydrate", action="store_true", help="Restore needed images in a sparse Git checkout")
    args = parser.parse_args()

    search = json.loads(args.search_results.read_text(encoding="utf-8"))
    if search["status"] == "invalid_dates":
        print("No label processing: search dates were invalid", file=sys.stderr)
        return 1
    ids = search["new_ttb_ids"]
    if any(not isinstance(ttbid, str) or not re.fullmatch(r"[0-9]+", ttbid) for ttbid in ids):
        raise ValueError("Search results must contain numeric TTB IDs")

    results = dict.fromkeys(ids, {"download": "deferred", "ocr": "deferred"})
    try:
        results.update(process_ids(ids, Path("labels"), hydrate=args.hydrate))
    finally:
        report = batch_report(results)
        args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(f"Download: {report['counts']['download']}; OCR: {report['counts']['ocr']}")
        print(f"Incomplete IDs: {', '.join(report['failed_ids']) or 'none'}")
    return int(bool(report["failed_ids"]))


if __name__ == "__main__":
    sys.exit(main())
