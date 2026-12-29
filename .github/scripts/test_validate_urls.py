import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, call, patch
import urllib.error

import validate_urls


class UrlValidationTests(unittest.TestCase):
    def test_pr_checks_new_and_changed_urls_but_not_other_edits_or_removals(self):
        header = 'Name,Batch,ReleaseYear,Proof,url\n'
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory) / 'base.csv'
            current = Path(directory) / 'current.csv'
            base.write_text(header + (
                '"Example, A",1,2024,90,https://example.com/unchanged\n'
                '"Example, A",1,2025,90,https://example.com/old\n'
                'B,1,2025,90,https://example.com/removed\n'
                'C,1,2025,90,https://example.com/deleted\n'
            ), encoding='utf-8')
            current.write_text(header + (
                'D,1,2025,90,https://example.com/new\n'
                'E,1,2025,90,https://example.com/new\n'
                'B,1,2025,90,\n'
                '"Example, A",1,2025,90,https://example.com/changed\n'
                '"Example, A",1,2024,100,https://example.com/unchanged\n'
            ), encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()), patch.object(
                validate_urls, 'validate_url', return_value=(False, 'HTTP 404', False)
            ) as check:
                self.assertFalse(validate_urls.validate_csv_urls(current, delay=0, base=base))
                self.assertEqual(check.call_args_list, [
                    call('https://example.com/new'),
                    call('https://example.com/changed'),
                ])

    def test_unchanged_pr_skips_network_but_full_scan_checks_existing_url(self):
        with tempfile.TemporaryDirectory() as directory:
            current = Path(directory) / 'current.csv'
            current.write_text('Name,Batch,ReleaseYear,url\nA,1,2025,https://example.com/a\n',
                               encoding='utf-8')
            with contextlib.redirect_stdout(io.StringIO()), patch.object(
                validate_urls, 'validate_url', return_value=(True, '', False)
            ) as check:
                self.assertTrue(validate_urls.validate_csv_urls(current, base=current))
                check.assert_not_called()
                self.assertTrue(validate_urls.validate_csv_urls(current))
                check.assert_called_once_with('https://example.com/a')


class HeadFallbackTests(unittest.TestCase):
    @staticmethod
    def http_error(code):
        return urllib.error.HTTPError('https://example.com', code, 'error', {}, io.BytesIO())

    def check(self, *outcomes):
        responses = [self.http_error(o) if o >= 400 else MagicMock(status=o) for o in outcomes]
        for response in responses:
            if not isinstance(response, Exception):
                response.__enter__.return_value = response
        with patch.object(validate_urls.urllib.request, 'urlopen', side_effect=responses) as fetch:
            result = validate_urls.validate_url('https://example.com/page')
        return result, [c.args[0].get_method() for c in fetch.call_args_list]

    def test_rejected_or_blocked_head_is_retried_with_get(self):
        for code in (403, 405, 501):
            with self.subTest(code=code):
                self.assertEqual(self.check(code, 200), ((True, '', False), ['HEAD', 'GET']))

    def test_get_result_is_reported_when_fallback_also_fails(self):
        self.assertEqual(self.check(405, 404), ((False, 'HTTP 404', False), ['HEAD', 'GET']))
        self.assertEqual(self.check(403, 403), ((False, 'HTTP 403', True), ['HEAD', 'GET']))

    def test_other_head_failures_do_not_retry(self):
        self.assertEqual(self.check(404), ((False, 'HTTP 404', False), ['HEAD']))
