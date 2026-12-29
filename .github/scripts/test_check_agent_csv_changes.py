import contextlib
import csv
import io
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import check_agent_csv_changes as gate

REPO_CSV = Path(__file__).resolve().parents[2] / '_data' / 'whiskeyindex.csv'


class AgentCsvGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, self.cwd)
        self.git('init', '-q', '-b', 'main')
        self.git('config', 'user.email', 'test@example.com')
        self.git('config', 'user.name', 'Test')
        os.makedirs('_data')
        shutil.copy(REPO_CSV, gate.CSV_PATH)
        self.git('add', '.')
        self.git('commit', '-q', '-m', 'base')
        self.base = self.git('rev-parse', 'HEAD').strip()

    def git(self, *args):
        return subprocess.run(['git', *args], check=True, capture_output=True, text=True).stdout

    def rows(self):
        with open(gate.CSV_PATH, newline='', encoding='utf-8') as handle:
            reader = csv.DictReader(handle)
            return reader.fieldnames, list(reader)

    def write_rows(self, fieldnames, rows):
        with open(gate.CSV_PATH, 'w', newline='', encoding='utf-8') as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator='\n')
            writer.writeheader()
            writer.writerows(rows)

    def commit_on_branch(self, name='agent'):
        self.git('checkout', '-q', '-B', name)
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'agent change')

    def run_gate(self, *extra):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return gate.main(['--base', self.base, '--skip-network', '--summary', '', *extra])

    def test_no_agent_commits_passes(self):
        self.assertEqual(self.run_gate(), 0)

    def test_uncommitted_edits_are_not_candidates(self):
        Path('README.md').write_text('not committed')
        self.assertEqual(self.run_gate(), 0)

    def test_changes_outside_csv_are_blocked(self):
        Path('labels').mkdir()
        Path('labels/new.md').write_text('label')
        self.commit_on_branch()
        self.assertEqual(self.run_gate(), 1)

    def test_valid_csv_change_passes(self):
        fieldnames, rows = self.rows()
        rows[0]['url'] = ''
        self.write_rows(fieldnames, rows)
        self.commit_on_branch()
        self.assertEqual(self.run_gate(), 0)

    def test_mass_row_removal_is_blocked(self):
        fieldnames, rows = self.rows()
        self.write_rows(fieldnames, rows[10:])
        self.commit_on_branch()
        self.assertEqual(self.run_gate(), 1)
        self.assertEqual(self.run_gate('--max-removed-rows', '10'), 0)

    def test_every_branch_with_commits_is_checked(self):
        fieldnames, rows = self.rows()
        self.write_rows(fieldnames, rows[10:])
        self.commit_on_branch('bad')
        self.git('checkout', '-q', 'main')
        self.assertEqual(self.run_gate(), 1)

    def test_url_repair_only_touches_reported_urls(self):
        fieldnames, rows = self.rows()
        index = next(i for i, row in enumerate(rows) if row['url'])
        broken = rows[index]['url']
        rows[index]['url'] = ''
        self.write_rows(fieldnames, rows)
        self.commit_on_branch()
        report = Path(self.tmp, 'broken.txt')

        report.write_text('https://example.com/unrelated\n')
        self.assertEqual(self.run_gate('--mode', 'url-repair', '--broken-urls', str(report)), 1)

        report.write_text(broken + '\n')
        self.assertEqual(self.run_gate('--mode', 'url-repair', '--broken-urls', str(report)), 0)

    def test_url_repair_rejects_other_column_changes(self):
        fieldnames, rows = self.rows()
        rows[0]['Proof'] = '1' + rows[0]['Proof']
        self.write_rows(fieldnames, rows)
        self.commit_on_branch()
        report = Path(self.tmp, 'broken.txt')
        report.write_text('')
        self.assertEqual(self.run_gate('--mode', 'url-repair', '--broken-urls', str(report)), 1)


if __name__ == '__main__':
    unittest.main()
