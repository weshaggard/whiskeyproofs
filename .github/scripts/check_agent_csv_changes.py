#!/usr/bin/env python3
"""
Trusted publication gate for agentic workflows that edit _data/whiskeyindex.csv.

Runs as a deterministic post-step after the agent finishes, outside the agent's
control. Every local branch with commits beyond the pre-agent base commit is a
candidate for a create_pull_request safe output, so each one is checked:

1. Only allowed paths changed (default: _data/whiskeyindex.csv).
2. The CSV passes validate_whiskey_data.py.
3. Newly introduced URLs are reachable (definitive failures block; transient
   failures such as 403/429/5xx/timeouts are warnings).
4. Newly introduced TTB IDs are checked with validate_ttb_urls.py
   (exit 1 blocks; exit 3 "registry unavailable" is a warning, never a failure).
5. Mode-specific limits:
   - release:    at most --max-removed-rows Name/Batch keys may disappear.
   - url-repair: only the url column may change, and only for URLs listed in
                 --broken-urls (produced by the pre-agent validate_urls.py scan).

Exit codes: 0 all candidate branches passed (warnings allowed), 1 a check failed,
2 usage or git error.
"""

import argparse
import csv
import io
import os
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

SCRIPTS_DIR = Path(__file__).resolve().parent
CSV_PATH = '_data/whiskeyindex.csv'
TTB_UNAVAILABLE_EXIT = 3

sys.path.insert(0, str(SCRIPTS_DIR))


class GateError(Exception):
    pass


GIT_SAFE_CONFIG = ['--no-replace-objects', '-c', 'core.fsmonitor=false', '-c', 'core.hooksPath=/dev/null']


def git(*args: str) -> str:
    # The agent controls the working tree and .git/config, so disable config
    # hooks that could run commands and external diff/textconv drivers.
    command = ['git', *GIT_SAFE_CONFIG, *args]
    if args and args[0] in ('diff', 'show'):
        command[len(GIT_SAFE_CONFIG) + 2:len(GIT_SAFE_CONFIG) + 2] = ['--no-ext-diff', '--no-textconv']
    result = subprocess.run(command, capture_output=True, encoding='utf-8')
    if result.returncode != 0:
        raise GateError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def read_csv_text(text: str) -> List[Dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text)))


def row_key(row: Dict[str, str]) -> Tuple[str, str]:
    return (row.get('Name', '').strip(), row.get('Batch', '').strip())


def candidate_branches(base: str) -> List[str]:
    refs = git('for-each-ref', '--format=%(refname:short)', 'refs/heads').split()
    return [ref for ref in refs if git('rev-list', '--count', f'{base}..{ref}').strip() != '0']


def changed_paths(base: str, ref: str) -> List[str]:
    return [p for p in git('diff', '--name-only', base, ref).splitlines() if p]


def new_values(base_rows: Iterable[Dict[str, str]], head_rows: Iterable[Dict[str, str]],
               column: str) -> List[str]:
    existing = {row.get(column, '').strip() for row in base_rows}
    seen: List[str] = []
    for row in head_rows:
        value = row.get(column, '').strip()
        if value and value not in existing and value not in seen:
            seen.append(value)
    return seen


def check_removed_rows(base_rows, head_rows, limit: int) -> List[str]:
    removed = Counter(row_key(r) for r in base_rows) - Counter(row_key(r) for r in head_rows)
    count = sum(removed.values())
    if count > limit:
        sample = ', '.join(f'{n} / {b}' for n, b in list(removed)[:10])
        return [f'{count} Name/Batch rows were removed (limit {limit}): {sample}']
    return []


def check_url_repair(base_rows, head_rows, broken_urls: Sequence[str]) -> List[str]:
    errors: List[str] = []
    if len(base_rows) != len(head_rows):
        return [f'URL repair changed the row count ({len(base_rows)} -> {len(head_rows)}); '
                'only the url column may change']
    broken = set(broken_urls)
    for index, (old, new) in enumerate(zip(base_rows, head_rows), start=2):
        for column in old:
            if column != 'url' and old.get(column) != new.get(column):
                errors.append(f'line {index}: column {column!r} changed; only url may change')
        old_url, new_url = old.get('url', '').strip(), new.get('url', '').strip()
        if old_url != new_url and old_url not in broken:
            errors.append(f'line {index}: url {old_url!r} was not reported broken but was changed')
    return errors


def check_urls(urls: Sequence[str]) -> Tuple[List[str], List[str]]:
    from validate_urls import validate_url

    errors, warnings = [], []
    for url in urls:
        ok, message, transient = validate_url(url)
        if ok:
            continue
        (warnings if transient else errors).append(f'{url}: {message}')
    return errors, warnings


def run_script(args: Sequence[str]) -> subprocess.CompletedProcess:
    env = {**os.environ, 'PYTHONIOENCODING': 'utf-8'}
    result = subprocess.run([sys.executable, *args], capture_output=True, encoding='utf-8',
                            errors='replace', env=env)
    sys.stdout.write(result.stdout)
    sys.stderr.write(result.stderr)
    return result


def check_branch(ref: str, args) -> Tuple[List[str], List[str]]:
    errors: List[str] = []
    warnings: List[str] = []

    paths = changed_paths(args.base, ref)
    disallowed = [p for p in paths if p not in args.allowed_path]
    if disallowed:
        errors.append('changes outside the allowed paths: ' + ', '.join(disallowed))
    if CSV_PATH not in paths:
        return errors, warnings

    base_rows = read_csv_text(git('show', f'{args.base}:{CSV_PATH}'))
    head_text = git('show', f'{ref}:{CSV_PATH}')
    head_rows = read_csv_text(head_text)

    with tempfile.TemporaryDirectory() as tmp:
        head_csv = os.path.join(tmp, 'whiskeyindex.csv')
        with open(head_csv, 'w', newline='', encoding='utf-8') as handle:
            handle.write(head_text)

        if run_script([str(SCRIPTS_DIR / 'validate_whiskey_data.py'), head_csv]).returncode != 0:
            errors.append('validate_whiskey_data.py failed')

        if args.mode == 'release':
            errors += check_removed_rows(base_rows, head_rows, args.max_removed_rows)
        else:
            broken = Path(args.broken_urls).read_text(encoding='utf-8').split()
            errors += check_url_repair(base_rows, head_rows, broken)

        if not args.skip_network:
            urls = new_values(base_rows, head_rows, 'url')
            print(f'Checking {len(urls)} new URL(s)')
            url_errors, url_warnings = check_urls(urls)
            errors += [f'broken URL {e}' for e in url_errors]
            warnings += [f'unverified URL {w}' for w in url_warnings]

            new_ttb_ids = new_values(base_rows, head_rows, 'TTB_ID')
            if args.mode == 'release' and new_ttb_ids:
                result = run_script([str(SCRIPTS_DIR / 'validate_ttb_urls.py'), '--csv', head_csv,
                                     '--ids', ','.join(new_ttb_ids)])
                if result.returncode == TTB_UNAVAILABLE_EXIT:
                    warnings.append('TTB registry unavailable; new TTB IDs were not verified')
                elif result.returncode != 0:
                    errors.append(f'validate_ttb_urls.py exited {result.returncode} '
                                  '(1 = confirmed-invalid TTB IDs, 2 = usage error)')
    return errors, warnings


def write_summary(path: Optional[str], results: Dict[str, Tuple[List[str], List[str]]]) -> None:
    lines = ['## Agent change gate', '']
    if not results:
        lines.append('No agent branches with commits; nothing to publish.')
    for ref, (errors, warnings) in results.items():
        lines.append(f"### `{ref}`: {'❌ blocked' if errors else '✅ passed'}")
        lines += [f'- ❌ {e}' for e in errors] + [f'- ⚠️ {w}' for w in warnings]
        lines.append('')
    text = '\n'.join(lines) + '\n'
    print(text)
    if path:
        with open(path, 'a', encoding='utf-8') as handle:
            handle.write(text)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--base', required=True, help='Commit the agent started from')
    parser.add_argument('--mode', choices=['release', 'url-repair'], default='release')
    parser.add_argument('--allowed-path', action='append', default=None,
                        help=f'Path agents may change (repeatable; default {CSV_PATH})')
    parser.add_argument('--max-removed-rows', type=int, default=5)
    parser.add_argument('--broken-urls', help='File listing URLs reported broken (url-repair mode)')
    parser.add_argument('--skip-network', action='store_true', help='Skip URL and TTB reachability checks')
    parser.add_argument('--summary', default=os.environ.get('GITHUB_STEP_SUMMARY'))
    args = parser.parse_args(argv)
    args.allowed_path = args.allowed_path or [CSV_PATH]
    if args.mode == 'url-repair' and not args.broken_urls:
        parser.error('--broken-urls is required in url-repair mode')

    try:
        results = {ref: check_branch(ref, args) for ref in candidate_branches(args.base)}
    except GateError as exc:
        print(f'❌ {exc}', file=sys.stderr)
        return 2
    write_summary(args.summary, results)
    return 1 if any(errors for errors, _ in results.values()) else 0


if __name__ == '__main__':
    sys.exit(main())
