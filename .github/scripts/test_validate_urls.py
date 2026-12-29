import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch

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
