#!/usr/bin/env python3
"""Unit tests for validate_ttb_urls.py (no live network access)."""

import csv
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import validate_ttb_urls as v  # noqa: E402

VALID_ID = '23001001000001'
INVALID_ID = '23001001000002'
DOWN_ID = '23001001000003'

VALID_BODY = b'<html><body>COLA detail</body></html>'
INVALID_BODY = b'<html><body>Unable to process request</body></html>'


class FakeResponse:
    def __init__(self, body: bytes, status: int = 200):
        self._body = body
        self.status = status

    def read(self, n=-1):
        return self._body if n is None or n < 0 else self._body[:n]


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError('https://ttbonline.gov', code, 'err', {}, io.BytesIO(b''))


def ttb_id_from_request(req) -> str:
    return req.full_url.rsplit('=', 1)[-1]


def fake_urlopen(behaviour):
    """behaviour maps TTB ID -> FakeResponse, exception, or list of either (consumed per call)."""
    def _urlopen(req, timeout=None, context=None):
        outcome = behaviour[ttb_id_from_request(req)]
        if isinstance(outcome, list):
            outcome = outcome.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome
    return _urlopen


def no_sleep(_seconds):
    pass


class ValidateTtbUrlTests(unittest.TestCase):
    def check(self, outcome, **kwargs):
        calls = []

        def _urlopen(req, timeout=None, context=None):
            calls.append(req.full_url)
            return fake_urlopen({VALID_ID: outcome})(req, timeout, context)

        sleeps = []
        with mock.patch('urllib.request.urlopen', _urlopen):
            result = v.validate_ttb_url(VALID_ID, sleep=sleeps.append, **kwargs)
        return result, calls, sleeps

    def test_label_page_is_verified(self):
        result, calls, _ = self.check(FakeResponse(VALID_BODY))
        self.assertEqual(result.status, v.STATUS_VERIFIED)
        self.assertEqual(len(calls), 1)

    def test_ttb_error_body_is_invalid_without_retry(self):
        result, calls, _ = self.check(FakeResponse(INVALID_BODY))
        self.assertEqual(result.status, v.STATUS_INVALID)
        self.assertEqual(len(calls), 1)

    def test_http_errors_are_unavailable_and_retried_with_backoff(self):
        for code in (503, 500, 429, 403, 404):
            with self.subTest(code=code):
                result, calls, sleeps = self.check(
                    [http_error(code), http_error(code), http_error(code)], retries=2, backoff=1.5)
                self.assertEqual(result.status, v.STATUS_UNAVAILABLE)
                self.assertEqual(result.detail, f'HTTP {code}')
                self.assertEqual(len(calls), 3)
                self.assertEqual(sleeps, [1.5, 3.0])

    def test_network_errors_are_unavailable(self):
        errors = [
            urllib.error.URLError(OSError(101, 'Network is unreachable')),
            urllib.error.URLError(socket.gaierror(-2, 'Name or service not known')),
            socket.timeout('timed out'),
            ConnectionResetError(104, 'Connection reset by peer'),
            OSError(113, 'No route to host'),
        ]
        for error in errors:
            with self.subTest(error=repr(error)):
                result, _, _ = self.check([error], retries=0)
                self.assertEqual(result.status, v.STATUS_UNAVAILABLE)

    def test_transient_failure_then_success_is_verified(self):
        result, calls, _ = self.check([http_error(503), FakeResponse(VALID_BODY)], retries=2)
        self.assertEqual(result.status, v.STATUS_VERIFIED)
        self.assertEqual(result.attempts, 2)
        self.assertEqual(len(calls), 2)

    def test_certificate_error_falls_back_to_lenient_tls(self):
        contexts = []

        def _urlopen(req, timeout=None, context=None):
            contexts.append(context)
            if context is None:
                raise urllib.error.URLError('[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed')
            return FakeResponse(INVALID_BODY)

        with mock.patch('urllib.request.urlopen', _urlopen):
            result = v.validate_ttb_url(VALID_ID, sleep=no_sleep)
        self.assertEqual(result.status, v.STATUS_INVALID)
        self.assertIsNone(contexts[0])
        self.assertIsNotNone(contexts[1])

    def test_network_error_after_certificate_fallback_is_unavailable(self):
        result, calls, _ = self.check([
            urllib.error.URLError('[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed'),
            urllib.error.URLError(OSError(101, 'Network is unreachable')),
        ], retries=0)
        self.assertEqual(result.status, v.STATUS_UNAVAILABLE)
        self.assertIn('Network is unreachable', result.detail)
        self.assertEqual(len(calls), 2)


class ValidateCsvTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.csv_path = os.path.join(self.tmp.name, 'whiskeyindex.csv')

    def write_csv(self, ids):
        with open(self.csv_path, 'w', encoding='utf-8', newline='') as f:
            writer = csv.writer(f, lineterminator='\n')
            writer.writerow(['Name', 'Batch', 'TTB_ID'])
            for i, ttb_id in enumerate(ids):
                writer.writerow([f'Whiskey {i}', f'B{i}', ttb_id])

    def read_ids(self):
        with open(self.csv_path, encoding='utf-8', newline='') as f:
            return [row['TTB_ID'] for row in csv.DictReader(f)]

    def run_validation(self, behaviour, **kwargs):
        kwargs.setdefault('retries', 0)
        with mock.patch('urllib.request.urlopen', fake_urlopen(behaviour)), redirect_stdout(io.StringIO()):
            return v.validate_and_update_csv(self.csv_path, delay=0, sleep=no_sleep, **kwargs)

    def test_apply_removes_only_confirmed_invalid_ids(self):
        ids = [VALID_ID] * 8 + [INVALID_ID, DOWN_ID]
        self.write_csv(ids)
        summary = self.run_validation({
            VALID_ID: FakeResponse(VALID_BODY),
            INVALID_ID: FakeResponse(INVALID_BODY),
            DOWN_ID: urllib.error.URLError(OSError(101, 'Network is unreachable')),
        }, dry_run=False, max_unavailable_rate=0.5)
        self.assertEqual(summary['exit_code'], v.EXIT_INVALID_FOUND)
        self.assertEqual(summary['status'], 'invalid_found')
        self.assertEqual(summary['counts'], {'verified': 1, 'invalid': 1, 'unavailable': 1})
        self.assertEqual(summary['removed'], 1)
        self.assertEqual(self.read_ids(), [VALID_ID] * 8 + ['', DOWN_ID])

    def test_unavailable_below_threshold_is_not_a_failure(self):
        self.write_csv([VALID_ID, DOWN_ID, '23001001000004', '23001001000005', '23001001000006'])
        behaviour = {i: FakeResponse(VALID_BODY) for i in ['23001001000004', '23001001000005', '23001001000006']}
        behaviour[VALID_ID] = FakeResponse(VALID_BODY)
        behaviour[DOWN_ID] = http_error(503)
        summary = self.run_validation(behaviour, dry_run=False, max_unavailable_rate=0.25)
        self.assertEqual(summary['exit_code'], v.EXIT_OK)
        self.assertEqual(summary['counts']['unavailable'], 1)
        self.assertFalse(summary['applied'])

    def test_registry_outage_stops_early_and_does_not_mutate_csv(self):
        ids = [f'2400100100{n:04d}' for n in range(30)] + [INVALID_ID]
        self.write_csv(ids)
        with open(self.csv_path, 'rb') as f:
            before = f.read()
        behaviour = {i: http_error(503) for i in ids}
        behaviour[INVALID_ID] = FakeResponse(INVALID_BODY)
        summary = self.run_validation(behaviour, dry_run=False, outage_sample_size=10)
        self.assertEqual(summary['exit_code'], v.EXIT_REGISTRY_UNAVAILABLE)
        self.assertTrue(summary['outage'])
        self.assertEqual(summary['checked'], 10)
        self.assertEqual(len(summary['not_checked']), 21)
        self.assertFalse(summary['applied'])
        with open(self.csv_path, 'rb') as f:
            self.assertEqual(f.read(), before)

    def test_outage_with_confirmed_invalid_still_does_not_mutate(self):
        self.write_csv([INVALID_ID, DOWN_ID])
        summary = self.run_validation({
            INVALID_ID: FakeResponse(INVALID_BODY),
            DOWN_ID: http_error(503),
        }, dry_run=False)
        self.assertEqual(summary['exit_code'], v.EXIT_REGISTRY_UNAVAILABLE)
        self.assertEqual(self.read_ids(), [INVALID_ID, DOWN_ID])

    def test_only_ids_limits_checks(self):
        self.write_csv([VALID_ID, INVALID_ID])
        summary = self.run_validation({VALID_ID: FakeResponse(VALID_BODY)}, only_ids={VALID_ID})
        self.assertEqual(summary['exit_code'], v.EXIT_OK)
        self.assertEqual(list(summary['results']), [VALID_ID])


class MainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.csv_path = os.path.join(self.tmp.name, 'whiskeyindex.csv')

    def write_csv(self, ids):
        with open(self.csv_path, 'w', encoding='utf-8', newline='') as f:
            f.write('Name,Batch,TTB_ID\n')
            for i, ttb_id in enumerate(ids):
                f.write(f'W{i},B{i},{ttb_id}\n')

    def run_main(self, argv, behaviour):
        with mock.patch('urllib.request.urlopen', fake_urlopen(behaviour)), \
                mock.patch('time.sleep', no_sleep), redirect_stdout(io.StringIO()):
            return v.main(argv)

    def test_json_summary_and_ids_argument(self):
        self.write_csv([VALID_ID, INVALID_ID, DOWN_ID])
        summary_path = os.path.join(self.tmp.name, 'summary.json')
        code = self.run_main(
            ['--csv', self.csv_path, '--ids', f'{INVALID_ID},{VALID_ID}', '--retries', '0',
             '--json-summary', summary_path],
            {VALID_ID: FakeResponse(VALID_BODY), INVALID_ID: FakeResponse(INVALID_BODY)})
        self.assertEqual(code, v.EXIT_INVALID_FOUND)
        with open(summary_path, encoding='utf-8') as f:
            summary = json.load(f)
        self.assertEqual(summary['status'], 'invalid_found')
        self.assertTrue(summary['dry_run'])
        self.assertEqual([e['ttb_id'] for e in summary['invalid']], [INVALID_ID])

    def test_changed_since_only_checks_new_ids(self):
        git = ['git', '-C', self.tmp.name, '-c', 'user.name=t', '-c', 'user.email=t@example.com',
               '-c', 'core.autocrlf=false']
        subprocess.run(git[:3] + ['init', '-q'], check=True)
        self.write_csv([VALID_ID])
        subprocess.run(git + ['add', '.'], check=True)
        subprocess.run(git + ['commit', '-q', '-m', 'base'], check=True)
        self.write_csv([VALID_ID, INVALID_ID])
        summary_path = os.path.join(self.tmp.name, 'summary.json')
        # VALID_ID is unchanged and must not be requested (it is absent from behaviour).
        code = self.run_main(
            ['--csv', self.csv_path, '--changed-since', 'HEAD', '--retries', '0', '--json-summary', summary_path],
            {INVALID_ID: FakeResponse(INVALID_BODY)})
        self.assertEqual(code, v.EXIT_INVALID_FOUND)
        with open(summary_path, encoding='utf-8') as f:
            self.assertEqual(list(json.load(f)['results']), [INVALID_ID])

    def test_bad_git_ref_is_usage_error(self):
        self.write_csv([VALID_ID])
        subprocess.run(['git', '-C', self.tmp.name, 'init', '-q'], check=True)
        with mock.patch('sys.stderr', io.StringIO()):
            code = self.run_main(['--csv', self.csv_path, '--changed-since', 'no-such-ref'], {})
        self.assertEqual(code, v.EXIT_USAGE_ERROR)


if __name__ == '__main__':
    unittest.main()
