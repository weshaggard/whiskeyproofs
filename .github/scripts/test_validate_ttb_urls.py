import contextlib
import errno
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import urllib.error

import validate_ttb_urls as validator


class TTBNetworkErrorTests(unittest.TestCase):
    def test_network_unreachable_is_transient_in_all_request_paths(self):
        error = OSError(errno.ENETUNREACH, "Network is unreachable")
        for failures in (
            [urllib.error.URLError(error)],
            [error],
            [urllib.error.URLError("CERTIFICATE_VERIFY_FAILED"), urllib.error.URLError(error)],
        ):
            with self.subTest(failures=failures), patch.object(
                validator.urllib.request, "urlopen", side_effect=failures
            ):
                valid, _, message = validator.validate_ttb_url("24130001000043")
                self.assertFalse(valid)
                self.assertTrue(message.startswith(validator.TRANSIENT_ERROR_PREFIX))
                self.assertIn("Network is unreachable", message)

    def test_apply_preserves_unreachable_id_but_removes_invalid_id(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "index.csv"
            path.write_text(
                "Name,Batch,TTB_ID\n"
                "Unreachable,2024,24130001000043\n"
                "Invalid,2024,24130001000044\n"
            )
            response = MagicMock(status=200)
            response.read.return_value = b"Unable to process request"
            with patch.object(validator.urllib.request, "urlopen", side_effect=[
                urllib.error.URLError(OSError(errno.ENETUNREACH, "Network is unreachable")),
                response,
            ]), contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertFalse(validator.validate_and_update_csv(str(path), delay=0))
            self.assertIn("Warnings (transient errors): 1", output.getvalue())
            self.assertIn("Invalid TTB IDs: 1", output.getvalue())
            self.assertEqual(
                path.read_text(),
                "Name,Batch,TTB_ID\n"
                "Unreachable,2024,24130001000043\n"
                "Invalid,2024,\n",
            )

    def test_unreachable_id_does_not_fail_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "index.csv"
            original = "Name,Batch,TTB_ID\nUnreachable,2024,24130001000043\n"
            path.write_text(original)
            with patch.object(validator.urllib.request, "urlopen", side_effect=OSError(
                errno.ENETUNREACH, "Network is unreachable"
            )), contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(validator.validate_and_update_csv(str(path), delay=0))
            self.assertEqual(path.read_text(), original)


if __name__ == "__main__":
    unittest.main()
