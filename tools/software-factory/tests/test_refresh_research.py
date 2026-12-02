import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from refresh_research import download, refresh

SEC = "https://www.sec.gov/search-filings/edgar-application-programming-interfaces"
PYDOC = "https://docs.python.org/3.12/library/decimal.html"


class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.pack = Path(self.temp.name) / "source.json"
        self.out = Path(self.temp.name) / "new.json"
        self.sources = [
            {"id": "sec", "url": SEC, "text": "Apply to the entire filing entity"},
            {
                "id": "python",
                "url": PYDOC,
                "text": "Decimal numbers can be represented exactly.",
            },
        ]

    def write(self):
        self.pack.write_text(json.dumps(self.sources))

    def test_exact_excerpts_atomic_and_bounded_sources(self):
        self.write()
        bodies = {
            SEC: b"<p>Apply&nbsp;to the <strong>entire</strong> filing entity</p>",
            PYDOC: b"<span>Decimal numbers can be represented exactly.</span>",
        }
        calls = []

        def fetch(url, agent):
            calls.append((url, agent))
            return bodies[url], "utf-8"

        refresh(self.pack, self.out, "DeclaredOrg contact@example.com", fetch=fetch)
        self.assertEqual([url for url, _ in calls], [SEC, PYDOC])
        data = json.loads(self.out.read_text())
        self.assertEqual(data[0]["text"], self.sources[0]["text"])
        self.assertEqual(
            data[0]["content_sha256"], hashlib.sha256(bodies[SEC]).hexdigest()
        )
        self.assertIn("fetched_at", data[1])
        with self.assertRaises(FileExistsError):
            refresh(self.pack, self.out, "DeclaredOrg", fetch=lambda *_: self.fail())

    def test_missing_or_hidden_excerpts_never_publish(self):
        self.write()
        for html in (
            b"<script>Decimal numbers can be represented exactly.</script>",
            b"<p hidden><i>Decimal numbers can be represented exactly.</i></p>",
            b"<div>Decimal numbers can't be represented exactly.</div>",
        ):

            def fetch(url, agent, page=html):
                return (
                    (
                        b"<p>Apply to the entire filing entity</p>"
                        if url == SEC
                        else page
                    ),
                    "utf-8",
                )

            with self.assertRaisesRegex(ValueError, "excerpt absent"):
                refresh(self.pack, self.out, "DeclaredOrg", fetch=fetch)
            self.assertEqual(list(self.out.parent.iterdir()), [self.pack])

    def test_validate_all_urls_before_any_public_contact(self):
        for url in (
            "https://www.sec.gov.evil.example/document",
            "https://name@www.sec.gov/x",
            "http://docs.python.org/library",
            "https://docs.python.org:443/page",
            "https://docs.python.org/x?private=1",
            "https://www.sec.gov/x#fragment",
            "https://docs.python.org/x/../new",
            "https://docs.python.org/3/%1f",
            "https://docs.python.org/x\r\n/abc",
            "https://127.0.0.1/page",
        ):
            self.sources[1]["url"] = url
            self.write()
            with self.assertRaises(ValueError):
                refresh(
                    self.pack,
                    self.out,
                    "DeclaredOrg",
                    fetch=lambda *_: self.fail("network"),
                )
            self.assertFalse(self.out.exists())

    def test_http_redirect_has_no_second_request(self):
        client = MagicMock()
        reply = client.getresponse.return_value.__enter__.return_value
        reply.status = 302
        with (
            patch("refresh_research.http.client.HTTPSConnection", return_value=client),
            self.assertRaisesRegex(ValueError, "no redirects"),
        ):
            download(SEC, "DeclaredOrg")
        self.assertEqual(client.request.call_count, 1)
        client.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
