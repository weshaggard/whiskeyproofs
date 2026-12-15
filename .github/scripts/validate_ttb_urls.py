#!/usr/bin/env python3
"""
TTB URL validation script for whiskeyindex.csv

This script validates TTB IDs by checking if their generated URLs resolve correctly.
It follows the same logic used in index.md:
- TTB IDs with prefix < 9 (00-08, representing 2000-2008) use publicViewImage.do format
- TTB IDs with prefix >= 9 (09+, representing 2009 onward, plus 1980s-1990s) use viewColaDetails.do format

Every checked ID ends up in exactly one of three states:
- verified:  the registry returned the label page.
- invalid:   the registry explicitly answered "Unable to process request".
- unavailable: the registry could not be reached or answered with an error
  (HTTP 5xx/429/403, timeouts, DNS/network/OS errors, ...). These are never
  treated as invalid IDs.

Only confirmed-invalid IDs are removed under --apply, and nothing is removed
when the unavailable rate indicates a registry outage.

Exit codes:
    0  no confirmed-invalid IDs (and no outage)
    1  confirmed-invalid TTB IDs were found
    2  command-line / input error
    3  TTB registry unavailable (outage safety stop; CSV not modified)
"""

import argparse
import csv
import json
import os
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, asdict
from typing import Callable, Dict, Iterable, List, Optional, Set

# TTB URL format threshold - prefixes < 9 use old format, >= 9 use new format
# This matches the logic in index.md and reflects the TTB system change around 2009
URL_FORMAT_THRESHOLD = 9

# Default year prefix for invalid TTB ID formats
# Using 9 (representing 2009+) as it routes to the new format which is most common
DEFAULT_YEAR_PREFIX = 9

# TTB website returns 200 even for invalid IDs, so we need to read the response body
HTTP_METHOD = 'GET'
USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'

# Error message that indicates an invalid TTB ID
# TTB returns this in the response body even when HTTP status is 200
TTB_ERROR_MESSAGE = 'Unable to process request'

# Error messages appear early in the response, no need to read entire page
MAX_CONTENT_BYTES = 10000

STATUS_VERIFIED = 'verified'
STATUS_INVALID = 'invalid'
STATUS_UNAVAILABLE = 'unavailable'

EXIT_OK = 0
EXIT_INVALID_FOUND = 1
EXIT_USAGE_ERROR = 2
EXIT_REGISTRY_UNAVAILABLE = 3

DEFAULT_RETRIES = 2
DEFAULT_BACKOFF = 2.0
MAX_BACKOFF_SECONDS = 30.0
DEFAULT_MAX_UNAVAILABLE_RATE = 0.2
# Minimum number of unique IDs checked before the outage circuit breaker can trip
DEFAULT_OUTAGE_SAMPLE_SIZE = 20


@dataclass
class ValidationResult:
    status: str
    url: str
    detail: str = ''
    attempts: int = 1


def generate_ttb_url(ttb_id: str) -> str:
    """Generate TTB URL based on the ID prefix, matching index.md logic."""
    try:
        year_prefix = int(ttb_id[:2])
    except (ValueError, IndexError):
        year_prefix = DEFAULT_YEAR_PREFIX

    # Note: Older IDs from 1980s-1990s (prefix 83-99) use new format
    if year_prefix < URL_FORMAT_THRESHOLD:
        return f"https://ttbonline.gov/colasonline/publicViewImage.do?id={ttb_id}"
    return f"https://ttbonline.gov/colasonline/viewColaDetails.do?action=publicFormDisplay&ttbid={ttb_id}"


def _is_certificate_error(error: BaseException) -> bool:
    text = str(error)
    return 'CERTIFICATE_VERIFY_FAILED' in text or 'certificate' in text.lower()


def _lenient_ssl_context() -> ssl.SSLContext:
    # TTB's government site has intermediate certificate chain issues in some
    # environments. We only check whether a public page exists (no sensitive
    # data), so fall back to unverified TLS only after strict verification fails.
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return context


def _fetch_once(url: str, timeout: float, context: Optional[ssl.SSLContext]) -> ValidationResult:
    """Perform a single request and classify the outcome. Raises nothing."""
    try:
        req = urllib.request.Request(url, method=HTTP_METHOD)
        req.add_header('User-Agent', USER_AGENT)
        if context is None:
            response = urllib.request.urlopen(req, timeout=timeout)
        else:
            response = urllib.request.urlopen(req, timeout=timeout, context=context)
        status = getattr(response, 'status', None)
        if status != 200:
            return ValidationResult(STATUS_UNAVAILABLE, url, f"HTTP {status}")
        content = response.read(MAX_CONTENT_BYTES).decode('utf-8', errors='ignore')
        if TTB_ERROR_MESSAGE in content:
            return ValidationResult(STATUS_INVALID, url, f"TTB Error: {TTB_ERROR_MESSAGE}")
        return ValidationResult(STATUS_VERIFIED, url)
    except urllib.error.HTTPError as e:
        # HTTP errors (5xx, 429, 403 throttling, ...) say nothing definitive
        # about the ID itself; TTB answers invalid IDs with 200 + error body.
        return ValidationResult(STATUS_UNAVAILABLE, url, f"HTTP {e.code}")
    except urllib.error.URLError as e:
        reason = e.reason if getattr(e, 'reason', None) is not None else e
        if context is None and (_is_certificate_error(e) or isinstance(reason, ssl.SSLCertVerificationError)):
            return _fetch_once(url, timeout, _lenient_ssl_context())
        return ValidationResult(STATUS_UNAVAILABLE, url, f"URL Error: {reason}")
    except ssl.SSLError as e:
        if context is None and _is_certificate_error(e):
            return _fetch_once(url, timeout, _lenient_ssl_context())
        return ValidationResult(STATUS_UNAVAILABLE, url, f"SSL Error: {e}")
    except Exception as e:  # timeouts, connection resets, OS errors, ...
        return ValidationResult(STATUS_UNAVAILABLE, url, f"{type(e).__name__}: {e}")


def validate_ttb_url(
    ttb_id: str,
    timeout: float = 10,
    retries: int = DEFAULT_RETRIES,
    backoff: float = DEFAULT_BACKOFF,
    sleep: Callable[[float], None] = time.sleep,
) -> ValidationResult:
    """
    Validate a TTB ID, retrying transient failures with exponential backoff.

    Returns a ValidationResult whose status is verified, invalid, or unavailable.
    """
    url = generate_ttb_url(ttb_id)
    attempts = max(0, retries) + 1
    result = ValidationResult(STATUS_UNAVAILABLE, url, 'not attempted', 0)
    for attempt in range(1, attempts + 1):
        result = _fetch_once(url, timeout, None)
        result.attempts = attempt
        if result.status != STATUS_UNAVAILABLE:
            return result
        if attempt < attempts:
            sleep(min(backoff * (2 ** (attempt - 1)), MAX_BACKOFF_SECONDS))
    return result


def _parse_id_args(values: Optional[Iterable[str]]) -> Set[str]:
    ids: Set[str] = set()
    for value in values or []:
        for part in value.replace(',', ' ').split():
            ids.add(part.strip())
    return ids


def load_base_ttb_ids(csv_path: str, git_ref: str) -> Set[str]:
    """Return the TTB IDs present in *csv_path* at *git_ref* (empty if the file did not exist)."""
    directory = os.path.dirname(os.path.abspath(csv_path))
    basename = os.path.basename(csv_path)
    result = subprocess.run(
        ['git', '-C', directory, 'show', f'{git_ref}:./{basename}'],
        capture_output=True, text=True, encoding='utf-8',
    )
    if result.returncode != 0:
        stderr = result.stderr.strip()
        if 'exists on disk, but not in' in stderr or 'does not exist in' in stderr:
            return set()
        raise RuntimeError(f"git show {git_ref}:{basename} failed: {stderr}")
    reader = csv.DictReader(result.stdout.splitlines())
    return {(row.get('TTB_ID') or '').strip() for row in reader if (row.get('TTB_ID') or '').strip()}


def validate_and_update_csv(
    filename: str,
    delay: float = 0.3,
    dry_run: bool = False,
    only_ids: Optional[Set[str]] = None,
    retries: int = DEFAULT_RETRIES,
    backoff: float = DEFAULT_BACKOFF,
    timeout: float = 10,
    max_unavailable_rate: float = DEFAULT_MAX_UNAVAILABLE_RATE,
    outage_sample_size: int = DEFAULT_OUTAGE_SAMPLE_SIZE,
    sleep: Callable[[float], None] = time.sleep,
) -> Dict:
    """
    Validate TTB IDs in the CSV and (unless dry_run) clear confirmed-invalid ones.

    Returns a summary dict that includes an ``exit_code`` key.
    """
    with open(filename, 'r', encoding='utf-8', newline='') as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames
        rows = list(reader)

    ttb_entries = []
    for i, row in enumerate(rows):
        ttb_id = (row.get('TTB_ID') or '').strip()
        if not ttb_id:
            continue
        if only_ids is not None and ttb_id not in only_ids:
            continue
        ttb_entries.append({
            'row_index': i,
            'name': row.get('Name', ''),
            'batch': row.get('Batch', ''),
            'ttb_id': ttb_id,
        })

    unique_ids: List[str] = list(dict.fromkeys(entry['ttb_id'] for entry in ttb_entries))
    scope = 'selected ' if only_ids is not None else ''
    print(f"Validating {len(ttb_entries)} {scope}TTB ID entries ({len(unique_ids)} unique IDs) from {filename}...\n")
    if only_ids is not None:
        missing = sorted(only_ids - set(unique_ids))
        if missing:
            print(f"Note: {len(missing)} requested ID(s) not found in {filename}: {', '.join(missing)}\n")

    results: Dict[str, ValidationResult] = {}
    outage = False
    for index, ttb_id in enumerate(unique_ids, 1):
        result = validate_ttb_url(ttb_id, timeout=timeout, retries=retries, backoff=backoff, sleep=sleep)
        results[ttb_id] = result
        icon = {STATUS_VERIFIED: '✓', STATUS_INVALID: '❌', STATUS_UNAVAILABLE: '⚠️'}[result.status]
        line = f"{icon} [{index}/{len(unique_ids)}] TTB {ttb_id}: {result.status}"
        if result.detail:
            line += f" ({result.detail}; attempts={result.attempts})"
        print(line)
        if result.status != STATUS_VERIFIED:
            print(f"   URL: {result.url}")

        unavailable_so_far = sum(1 for r in results.values() if r.status == STATUS_UNAVAILABLE)
        if len(results) >= outage_sample_size and unavailable_so_far / len(results) > max_unavailable_rate:
            outage = True
            print(f"\n🛑 {unavailable_so_far}/{len(results)} checks could not reach the TTB registry; "
                  f"stopping early (max unavailable rate {max_unavailable_rate:.0%}).")
            break
        if index < len(unique_ids):
            sleep(delay)

    unchecked = [i for i in unique_ids if i not in results]
    counts = {s: sum(1 for r in results.values() if r.status == s)
              for s in (STATUS_VERIFIED, STATUS_INVALID, STATUS_UNAVAILABLE)}
    # Small subsets cannot reach the circuit breaker sample size, so re-check the final rate.
    if not outage and results and counts[STATUS_UNAVAILABLE] / len(results) > max_unavailable_rate:
        outage = True

    def entries_with(status: str) -> List[Dict]:
        return [dict(entry, url=results[entry['ttb_id']].url, detail=results[entry['ttb_id']].detail)
                for entry in ttb_entries
                if entry['ttb_id'] in results and results[entry['ttb_id']].status == status]

    invalid_entries = entries_with(STATUS_INVALID)
    unavailable_entries = entries_with(STATUS_UNAVAILABLE)

    print(f"\n{'=' * 70}\nVALIDATION SUMMARY\n{'=' * 70}")
    print(f"TTB ID entries in scope: {len(ttb_entries)}")
    print(f"Unique TTB IDs in scope: {len(unique_ids)}")
    print(f"Verified: {counts[STATUS_VERIFIED]}")
    print(f"Confirmed invalid: {counts[STATUS_INVALID]}")
    print(f"Registry unavailable: {counts[STATUS_UNAVAILABLE]}")
    if unchecked:
        print(f"Not checked (stopped early): {len(unchecked)}")

    if unavailable_entries:
        print(f"\n{'=' * 70}\nREGISTRY UNAVAILABLE (not treated as invalid):\n{'=' * 70}")
        for entry in unavailable_entries:
            print(f"⚠️ {entry['name']} - {entry['batch']} (TTB: {entry['ttb_id']}): {entry['detail']}")

    if invalid_entries:
        print(f"\n{'=' * 70}\nCONFIRMED INVALID TTB IDs:\n{'=' * 70}")
        for entry in invalid_entries:
            print(f"❌ {entry['name']} - {entry['batch']} (TTB: {entry['ttb_id']})\n   URL: {entry['url']}")

    applied = False
    removed = 0
    if outage:
        print(f"\n🛑 TTB registry appears to be unavailable "
              f"({counts[STATUS_UNAVAILABLE]}/{len(results)} checks failed to reach it). "
              f"No changes were made to {filename}; re-run when the registry recovers.")
        exit_code = EXIT_REGISTRY_UNAVAILABLE
    elif invalid_entries:
        if dry_run:
            print(f"\n⚠️  DRY RUN: Would remove {len(invalid_entries)} confirmed-invalid TTB ID entries "
                  f"(use --apply to actually remove them)")
        else:
            for entry in invalid_entries:
                row = rows[entry['row_index']]
                print(f"Removing TTB ID '{row['TTB_ID']}' from: {row.get('Name', '')} - {row.get('Batch', '')}")
                row['TTB_ID'] = ''
                removed += 1
            with open(filename, 'w', encoding='utf-8', newline='') as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames, lineterminator='\n')
                writer.writeheader()
                writer.writerows(rows)
            applied = True
            print(f"\n✅ Removed {removed} confirmed-invalid TTB IDs from {filename}")
        exit_code = EXIT_INVALID_FOUND
    else:
        if unavailable_entries:
            print("\n✅ No confirmed-invalid TTB IDs (some IDs could not be checked; see warnings above).")
        else:
            print("\n✅ All TTB IDs in scope are valid!")
        exit_code = EXIT_OK

    status_name = {EXIT_OK: 'ok', EXIT_INVALID_FOUND: 'invalid_found',
                   EXIT_REGISTRY_UNAVAILABLE: 'registry_unavailable'}[exit_code]
    strip = lambda items: [{k: v for k, v in e.items() if k != 'row_index'} for e in items]
    return {
        'status': status_name,
        'exit_code': exit_code,
        'csv': filename,
        'dry_run': dry_run,
        'applied': applied,
        'removed': removed,
        'outage': outage,
        'max_unavailable_rate': max_unavailable_rate,
        'entries_in_scope': len(ttb_entries),
        'unique_ids_in_scope': len(unique_ids),
        'checked': len(results),
        'not_checked': unchecked,
        'counts': counts,
        'invalid': strip(invalid_entries),
        'unavailable': strip(unavailable_entries),
        'results': {ttb_id: asdict(r) for ttb_id, r in results.items()},
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description='Validate TTB IDs in whiskeyindex.csv and remove confirmed-invalid ones',
        epilog='Exit codes: 0 ok, 1 confirmed-invalid IDs found, 2 usage error, 3 TTB registry unavailable.',
    )
    parser.add_argument('--csv', default='_data/whiskeyindex.csv',
                        help='Path to CSV file (default: _data/whiskeyindex.csv)')
    parser.add_argument('--apply', action='store_true',
                        help='Actually remove confirmed-invalid TTB IDs (default is dry-run)')
    parser.add_argument('--delay', type=float, default=0.3,
                        help='Delay between requests in seconds (default: 0.3)')
    parser.add_argument('--ids', nargs='+', metavar='TTB_ID',
                        help='Only validate these TTB IDs (space- or comma-separated)')
    parser.add_argument('--changed-since', metavar='GIT_REF',
                        help='Only validate TTB IDs that are not present in the CSV at GIT_REF (e.g. origin/main)')
    parser.add_argument('--retries', type=int, default=DEFAULT_RETRIES,
                        help=f'Retries per ID for unavailable responses (default: {DEFAULT_RETRIES})')
    parser.add_argument('--backoff', type=float, default=DEFAULT_BACKOFF,
                        help=f'Initial retry backoff in seconds, doubled per retry (default: {DEFAULT_BACKOFF})')
    parser.add_argument('--timeout', type=float, default=10,
                        help='Request timeout in seconds (default: 10)')
    parser.add_argument('--max-unavailable-rate', type=float, default=DEFAULT_MAX_UNAVAILABLE_RATE,
                        help='Treat the registry as down (no CSV changes, exit 3) when more than this fraction '
                             f'of checks are unavailable (default: {DEFAULT_MAX_UNAVAILABLE_RATE})')
    parser.add_argument('--json-summary', metavar='PATH',
                        help='Write a machine-readable JSON summary to PATH')
    args = parser.parse_args(argv)

    if not 0 <= args.max_unavailable_rate <= 1:
        parser.error('--max-unavailable-rate must be between 0 and 1')
    if args.retries < 0:
        parser.error('--retries must be >= 0')

    only_ids: Optional[Set[str]] = None
    if args.ids is not None:
        only_ids = _parse_id_args(args.ids)
    if args.changed_since:
        try:
            base_ids = load_base_ttb_ids(args.csv, args.changed_since)
            with open(args.csv, 'r', encoding='utf-8', newline='') as f:
                current_ids = {(r.get('TTB_ID') or '').strip() for r in csv.DictReader(f)}
        except (RuntimeError, OSError) as e:
            print(f"Error: {e}", file=sys.stderr)
            return EXIT_USAGE_ERROR
        changed = {i for i in current_ids - base_ids if i}
        only_ids = changed if only_ids is None else only_ids & changed
        print(f"{len(changed)} TTB ID(s) added or changed since {args.changed_since}.")

    dry_run = not args.apply
    if dry_run:
        print("=" * 70)
        print("DRY RUN MODE - No changes will be made")
        print("Use --apply to actually remove confirmed-invalid TTB IDs")
        print("=" * 70)
        print()

    try:
        summary = validate_and_update_csv(
            args.csv, delay=args.delay, dry_run=dry_run, only_ids=only_ids,
            retries=args.retries, backoff=args.backoff, timeout=args.timeout,
            max_unavailable_rate=args.max_unavailable_rate,
        )
    except OSError as e:
        print(f"Error: {e}", file=sys.stderr)
        return EXIT_USAGE_ERROR

    if args.json_summary:
        with open(args.json_summary, 'w', encoding='utf-8') as f:
            json.dump(summary, f, indent=2)
            f.write('\n')

    return summary['exit_code']


if __name__ == '__main__':
    sys.exit(main())
