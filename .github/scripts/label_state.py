"""Persistent download and OCR state, including legacy README inventories."""

import json
import re


STATE_FILE = "label_state.json"
OCR_HEADER = "## Extracted Label Text"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png"}


def valid_image(directory, name):
    path = directory / name
    return path.is_file() and path.stat().st_size > 0


def load_state(directory):
    path = directory / STATE_FILE
    if path.exists():
        state = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(state, dict) or state.get("version") != 1
                or not isinstance(state.get("download"), dict)
                or not isinstance(state.get("ocr"), dict)):
            raise ValueError(f"Invalid label state: {path}")
        for key in ("expected_images", "downloaded_images"):
            names = state["download"].get(key)
            if not isinstance(names, list) or any(
                not isinstance(name, str) or not re.fullmatch(r"[\w.-]+\.(?i:jpe?g|png)", name)
                for name in names
            ):
                raise ValueError(f"Invalid {key} in {path}")
        if any(state[stage].get("status") not in ("pending", "failed", "complete")
               for stage in ("download", "ocr")):
            raise ValueError(f"Invalid stage status in {path}")
        if not isinstance(state["download"].get("attachments", {}), dict):
            raise ValueError(f"Invalid attachments in {path}")
        return state

    # Legacy folders predate state tracking. Their README only lists images that
    # were saved, not the registry's full attachment inventory, so they stay
    # unverified until the downloader re-checks the registry.
    readme = directory / "README.md"
    content = readme.read_text(encoding="utf-8", errors="replace") if readme.exists() else ""
    known = list(dict.fromkeys(re.findall(
        r"!\[[^\]]*\]\((?:\./)?([\w.-]+\.(?:jpg|jpeg|png))\)", content, re.IGNORECASE
    )))
    return {
        "version": 1,
        "download": {
            "status": "pending",
            "expected_images": known,
            "downloaded_images": known,
        },
        "ocr": {"status": "pending"},
    }


def save_state(directory, state):
    path = directory / STATE_FILE
    staging = path.with_suffix(".json.part")
    staging.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    staging.replace(path)


def download_complete(state):
    download = state["download"]
    expected = download["expected_images"]
    return (download["status"] == "complete" and bool(expected)
            and set(expected) == set(download["downloaded_images"]))


def ocr_complete(directory, state):
    readme = directory / "README.md"
    return (download_complete(state) and state["ocr"]["status"] == "complete"
            and readme.is_file()
            and OCR_HEADER in readme.read_text(encoding="utf-8", errors="replace"))


def needs_processing(directory):
    try:
        return not ocr_complete(directory, load_state(directory))
    except ValueError as error:
        print(f"{directory.name}: {error}; will rebuild label state")
        return True


def legacy_ids(labels_dir):
    """Numeric label folders without persisted state, newest TTB IDs first."""
    if not labels_dir.is_dir():
        return []
    return sorted((path.name for path in labels_dir.iterdir()
                   if path.is_dir() and re.fullmatch(r"[0-9]+", path.name)
                   and not (path / STATE_FILE).exists()), reverse=True)


def pending_ids(labels_dir, legacy_limit=0):
    """Tracked IDs needing work, plus up to legacy_limit unverified legacy IDs."""
    tracked = sorted(path.parent.name for path in labels_dir.glob(f"*/{STATE_FILE}")
                     if re.fullmatch(r"[0-9]+", path.parent.name) and needs_processing(path.parent))
    return tracked + legacy_ids(labels_dir)[:max(legacy_limit, 0)]
