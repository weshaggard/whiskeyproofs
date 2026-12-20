import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import requests
from PIL import Image

import download_ttb_labels as downloader
import extract_label_text as ocr
import find_new_ttb_labels as discovery
import process_ttb_labels as processor
from label_state import STATE_FILE, load_state


EMPTY = "<h3>No results were found that match the search criteria specified.</h3>"


def results_html(ttbid, total=1, has_next=False):
    next_link = f'<a href="{discovery.TTBLabelFinder.NEXT_PAGE_URL}">Next &gt;</a>' if has_next else ""
    return (f"<p>Total Matching Records: {total}</p>"
            f'<a href="viewColaDetails.do?action=publicDisplaySearchBasic&amp;ttbid={ttbid}">Label</a>'
            f"{next_link}")


def response(body):
    return Mock(text=body)


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.finder = discovery.TTBLabelFinder()
        self.finder.session = Mock()

    def search(self):
        with patch.object(discovery.time, "sleep"):
            return self.finder.search_ttb_registry("12/01/2026", "12/07/2026")

    def test_explicit_empty_is_not_an_outage_or_unknown_page(self):
        self.finder.session.post.return_value = response(EMPTY)
        self.assertEqual(self.search().status, "complete")
        self.finder.session.post.return_value = response("<title>Service unavailable</title>")
        self.assertEqual(self.search().status, "failed")
        self.finder.session.post.side_effect = requests.ConnectionError("connection reset")
        outage = self.search()
        self.assertEqual(outage.status, "failed")
        self.assertIn("connection reset", outage.error)

    def test_pagination_failures_keep_collected_ids(self):
        self.finder.session.post.return_value = response(results_html("0012", 2, has_next=True))
        self.finder.session.get.side_effect = requests.Timeout("page timed out")
        search = self.search()
        self.assertEqual((search.status, search.ids, search.pages), ("partial", ["0012"], 1))
        self.assertIn("page 2", search.error)
        with patch.object(self.finder, "MAX_PAGES", 1):
            self.assertIn("page limit", self.search().error)

    def test_cannot_treat_missing_next_link_or_repeated_page_as_complete(self):
        self.finder.session.post.return_value = response(results_html("0012", 2))
        self.assertIn("registry reported 2", self.search().error)
        repeated = response(results_html("0012", 2, has_next=True))
        self.finder.session.post.return_value = repeated
        self.finder.session.get.return_value = repeated
        self.assertIn("no new TTB IDs", self.search().error)
        self.finder.session.get.return_value = response(results_html("0013", 2))
        self.assertEqual(self.search(), discovery.SearchResult(ids=["0012", "0013"], pages=2))

    def test_catchup_covers_every_day_without_using_checkpoint_for_manual_dates(self):
        end = date(2026, 12, 20)
        with patch.object(discovery, "datetime") as clock:
            clock.now.return_value.date.return_value = end
            self.assertEqual(discovery.resolve_dates("", "", "2026-12-01"), (date(2026, 12, 1), end))
            self.assertEqual(discovery.resolve_dates("", "2026-12-20", "2026-12-01"),
                             (date(2026, 12, 13), end))
        self.finder.session.post.return_value = response(EMPTY)
        search = discovery.search_windows(self.finder, date(2026, 12, 1), end, "", "100", "150")
        self.assertEqual(search.status, "complete")
        dates = [(call.kwargs["data"]["searchCriteria.dateCompletedFrom"],
                  call.kwargs["data"]["searchCriteria.dateCompletedTo"])
                 for call in self.finder.session.post.call_args_list]
        self.assertEqual(dates, [("12/01/2026", "12/07/2026"), ("12/08/2026", "12/14/2026"),
                                 ("12/15/2026", "12/20/2026")])
        for invalid in ("2026-2-01", "2026-02-30", "2026-12-01; echo unexpected"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                discovery.resolve_dates(invalid, end.isoformat())
        with self.assertRaisesRegex(ValueError, "Start date"):
            discovery.resolve_dates("2026-12-21", end.isoformat())


class ProcessingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.labels = self.root / "labels"
        self.directory = self.labels / "0012"
        self.addCleanup(patch.stopall)
        patch.object(downloader.time, "sleep").start()

    @staticmethod
    def image_http_response():
        data = io.BytesIO()
        Image.new("RGB", (8, 8), (255, 255, 255)).save(data, format="JPEG")
        return io.BytesIO(data.getvalue())

    def test_partial_download_retries_only_missing_attachment_then_only_ocr(self):
        detail = (b'<a href="publicViewAttachment.do?filename=FRONT%20A&amp;filetype=l">Front</a>'
                  b'<a href="publicViewAttachment.do?filename=FRONT%20B&amp;filetype=l">Other front</a>')
        unavailable = HTTPError("https://ttbonline.gov", 503, "Unavailable", {}, None)
        with patch.object(downloader.urllib.request, "urlopen", side_effect=[
            io.BytesIO(detail), self.image_http_response(), unavailable,
            io.BytesIO(detail), self.image_http_response(),
        ]) as http, patch.object(ocr, "extract_text_from_image", return_value=None):
            self.assertEqual(dict(processor.process_ids(["0012"], self.labels))["0012"],
                             {"download": "failed", "ocr": "deferred"})
            state = load_state(self.directory)
            self.assertEqual(state["download"]["downloaded_images"], ["front_label.jpg"])
            self.assertEqual(state["download"]["expected_images"], ["front_label.jpg", "label_2.jpg"])
            self.assertEqual(dict(processor.process_ids(["0012"], self.labels))["0012"],
                             {"download": "success", "ocr": "failed"})
            self.assertEqual(http.call_count, 5)
            self.assertIn("filename=FRONT+B", http.call_args.args[0].full_url)

        with patch.object(downloader.urllib.request, "urlopen") as http, \
                patch.object(ocr, "extract_text_from_image", return_value="") as read:
            self.assertEqual(dict(processor.process_ids(["0012"], self.labels))["0012"],
                             {"download": "skipped", "ocr": "success"})
            http.assert_not_called()
            self.assertEqual(read.call_count, 2)
        self.assertIn("No readable text", (self.directory / "README.md").read_text(encoding="utf-8"))
        self.assertFalse(discovery.needs_processing(self.directory))
        self.assertEqual(discovery.pending_ids(self.labels), [])

    def test_legacy_partial_with_ocr_is_requeued_and_verified_against_registry(self):
        self.directory.mkdir(parents=True)
        (self.directory / "README.md").write_text(
            "![Front](./front_label.jpg)\n\n## Extracted Label Text\n\nOld text\n", encoding="utf-8")
        (self.directory / "front_label.jpg").write_bytes(self.image_http_response().getvalue())
        (self.labels / "0013").mkdir()
        self.assertTrue(discovery.needs_processing(self.directory))
        self.assertEqual(discovery.pending_ids(self.labels), [])
        self.assertEqual(discovery.pending_ids(self.labels, legacy_limit=1), ["0013"])
        self.assertEqual(discovery.pending_ids(self.labels, legacy_limit=5), ["0013", "0012"])

        detail = (b'<a href="publicViewAttachment.do?filename=FRONT%20A&amp;filetype=l">Front</a>'
                  b'<a href="publicViewAttachment.do?filename=FRONT%20B&amp;filetype=l">Other front</a>')
        with patch.object(downloader.urllib.request, "urlopen", side_effect=[
            io.BytesIO(detail), self.image_http_response(),
        ]) as http, patch.object(ocr, "extract_text_from_image", return_value=""):
            self.assertEqual(dict(processor.process_ids(["0012"], self.labels))["0012"],
                             {"download": "success", "ocr": "success"})
        self.assertEqual(http.call_count, 2)
        self.assertIn("filename=FRONT+B", http.call_args.args[0].full_url)
        state = load_state(self.directory)
        self.assertEqual(state["download"]["expected_images"], ["front_label.jpg", "label_2.jpg"])
        self.assertEqual(discovery.pending_ids(self.labels, legacy_limit=5), ["0013"])

    def test_legacy_backfill_keeps_existing_ocr_when_no_images_are_downloaded(self):
        readme = "![Front](./front_label.jpg)\n\n## Extracted Label Text\n\nOld text\n"
        for ttbid in ("0012", "0013"):
            directory = self.labels / ttbid
            directory.mkdir(parents=True)
            (directory / "README.md").write_text(
                readme if ttbid == "0012" else "![Front](./front_label.jpg)\n", encoding="utf-8")
            (directory / "front_label.jpg").write_bytes(self.image_http_response().getvalue())

        detail = b'<a href="publicViewAttachment.do?filename=FRONT%20A&amp;filetype=l">Front</a>'
        with patch.object(downloader.urllib.request, "urlopen",
                          side_effect=lambda *args, **kwargs: io.BytesIO(detail)) as http, \
                patch.object(ocr, "extract_text_from_image", return_value="New text") as read:
            records = dict(processor.process_ids(["0012", "0013"], self.labels))
        self.assertEqual(http.call_count, 2)
        self.assertEqual(records["0012"], {"download": "success", "ocr": "skipped"})
        self.assertEqual(records["0013"], {"download": "success", "ocr": "success"})
        self.assertEqual(read.call_count, 1)
        self.assertEqual((self.directory / "README.md").read_text(encoding="utf-8"), readme)
        self.assertEqual(load_state(self.directory)["ocr"], {"status": "complete"})
        self.assertIn("New text", (self.labels / "0013" / "README.md").read_text(encoding="utf-8"))
        self.assertEqual(discovery.pending_ids(self.labels, legacy_limit=5), [])

    def test_failed_search_still_exports_and_processes_persisted_backlog(self):
        self.labels.mkdir()
        unavailable = HTTPError("https://ttbonline.gov", 503, "Unavailable", {}, None)
        with patch.object(downloader.urllib.request, "urlopen", side_effect=unavailable):
            records = dict(processor.process_ids(["0012", "0013"], self.labels))
        batch = processor.batch_report(records)
        self.assertEqual(batch["counts"]["download"]["failed"], 2)
        self.assertEqual(batch["counts"]["ocr"]["deferred"], 2)
        self.assertEqual(batch["failed_ids"], ["0012", "0013"])

        output = self.root / "search.json"
        with patch.object(discovery, "search_windows", return_value=discovery.SearchResult(error="outage")), \
                patch.object(sys, "argv", ["finder", "--labels-dir", str(self.labels), "--output", str(output)]):
            self.assertEqual(discovery.main(), 1)
        report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "failed")
        self.assertEqual(report["new_ttb_ids"], ["0012", "0013"])

    def test_sparse_checkout_hydrates_only_the_target_inventory(self):
        def git(*args):
            return subprocess.run(["git", "-C", str(self.root), *args], check=True,
                                  capture_output=True, text=True).stdout

        git("init")
        git("config", "user.name", "Label test")
        git("config", "user.email", "labels@example.invalid")
        for ttbid in ("0012", "0013"):
            directory = self.labels / ttbid
            directory.mkdir(parents=True)
            (directory / "README.md").write_text("![Front](./front_label.jpg)", encoding="utf-8")
            (directory / "front_label.jpg").write_bytes(self.image_http_response().getvalue())
        git("add", ".")
        git("commit", "-m", "Add fixtures")
        git("sparse-checkout", "set", "--no-cone", "/*", "!/labels/", "/labels/**/*.md", "/labels/**/*.json")
        self.assertFalse((self.directory / "front_label.jpg").exists())
        with contextlib.chdir(self.root):
            processor.hydrate_images(Path("labels") / "0012")
            (self.directory / "back_label.jpg").write_bytes(self.image_http_response().getvalue())
            (self.root / "unrelated.txt").touch()
            git("add", "--sparse", "-A", "--", "labels/")
        self.assertTrue((self.directory / "front_label.jpg").exists())
        self.assertFalse((self.labels / "0013" / "front_label.jpg").exists())
        self.assertEqual(git("diff", "--cached", "--name-only").splitlines(), ["labels/0012/back_label.jpg"])

    def test_captcha_defers_and_persists_remaining_ids(self):
        with patch.object(downloader.urllib.request, "urlopen",
                          return_value=io.BytesIO(b"<title>Captcha challenge</title>")) as http:
            records = dict(processor.process_ids(["0012", "0013"], self.labels))
        self.assertEqual(http.call_count, 1)
        self.assertEqual(records["0012"]["download"], "captcha")
        self.assertEqual(records["0013"]["download"], "deferred")
        self.assertTrue((self.labels / "0013" / STATE_FILE).is_file())
        self.assertEqual(discovery.pending_ids(self.labels), ["0012", "0013"])

    def test_processing_exit_and_report_include_successful_partial_work(self):
        search = self.root / "search.json"
        search.write_text(json.dumps({"status": "partial", "new_ttb_ids": ["0012", "0013"]}), encoding="utf-8")
        output = self.root / "processing.json"
        with patch.object(sys, "argv", ["processor", "--search-results", str(search), "--output", str(output)]), \
                patch.object(processor, "process_ids", return_value=iter([
                    ("0012", {"download": "success", "ocr": "success"}),
                    ("0013", {"download": "skipped", "ocr": "failed"}),
                ])):
            self.assertEqual(processor.main(), 1)
        report = json.loads(output.read_text(encoding="utf-8"))
        self.assertEqual(report["failed_ids"], ["0013"])
        self.assertEqual(report["counts"]["ocr"]["succeeded"], 1)
        self.assertEqual(report["counts"]["ocr"]["failed"], 1)

    def test_tesseract_failure_is_not_no_readable_text(self):
        import pytesseract

        image = self.root / "image.jpg"
        image.write_bytes(self.image_http_response().getvalue())
        with patch.object(ocr, "_get_easyocr_reader", return_value=None), \
                patch.object(pytesseract, "image_to_string", side_effect=pytesseract.TesseractError(1, "engine failed")):
            self.assertIsNone(ocr.extract_text_from_image(image))
        with patch.object(ocr, "_get_easyocr_reader", return_value=None), \
                patch.object(pytesseract, "image_to_string", return_value="123 @"):
            self.assertEqual(ocr.extract_text_from_image(image), "")


if __name__ == "__main__":
    unittest.main()


class ProofParsingTests(unittest.TestCase):
    def test_only_abv_matches_are_doubled(self):
        cases = {
            "70 PROOF": "70",
            "100 PROOF": "100",
            "PROOF | 120.00": "120",
            "75% ALC/VOL": "150",
            "ALC/VOL 63.55%": "127.1",
            "63.555% ALC/VOL": "127.11",
            "40%": "80",
        }
        for text, proof in cases.items():
            with self.subTest(text=text):
                self.assertEqual(ocr.extract_proof_and_age(text)[0], proof)
