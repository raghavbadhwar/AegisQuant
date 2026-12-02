"""Refresh operator-curated public excerpts into a new, immutable source pack."""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import signal
import tempfile
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

ALLOWED = {"www.sec.gov", "sec.gov", "docs.python.org", "www.quantconnect.com"}
LIMIT = 4 * 1024 * 1024
# Tuples keep the HTML vocabulary small and readable; Python folds literals at load time.
BLOCK = (
    "article",
    "aside",
    "br",
    "caption",
    "dd",
    "div",
    "dl",
    "dt",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "li",
    "p",
    "pre",
    "table",
    "td",
    "th",
    "tr",
)
VOID = (
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
)


class VisibleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        invisible = tag in {"head", "script", "style", "noscript", "template"} or (
            "hidden" in attrs
            or attrs.get("aria-hidden") == "true"
            or re.search(
                r"(?:display\s*:\s*none|visibility\s*:\s*hidden)",
                attrs.get("style") or "",
                re.IGNORECASE,
            )
        )
        if (self.hidden or invisible) and tag not in VOID:
            self.hidden.append(tag)
        elif not self.hidden and tag in BLOCK:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if self.hidden and tag in self.hidden:
            del self.hidden[len(self.hidden) - 1 - self.hidden[::-1].index(tag) :]
        elif not self.hidden and tag in BLOCK:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _public_url(url):
    if (
        not isinstance(url, str)
        or not url.isascii()
        or not re.fullmatch(r"[!-~]+", url)
    ):
        raise ValueError("unsafe source URL")
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc not in ALLOWED
        or parsed.query
        or parsed.fragment
        or not re.fullmatch(r"/[A-Za-z0-9_./-]+", parsed.path)
        or any(segment in (".", "..") for segment in parsed.path.split("/"))
    ):
        raise ValueError(
            "only canonical HTTPS document URLs on the fixed public hosts are allowed"
        )
    return parsed


def _timeout(*_):
    raise TimeoutError("source download exceeded the wall-clock deadline")


def download(url, user_agent):
    parsed = _public_url(url)
    conn = http.client.HTTPSConnection(parsed.hostname, timeout=12)
    previous = signal.signal(signal.SIGALRM, _timeout)
    signal.setitimer(signal.ITIMER_REAL, 15)
    try:
        conn.request(
            "GET",
            parsed.path,
            headers={"User-Agent": user_agent, "Accept": "text/html"},
        )
        with conn.getresponse() as response:
            if response.status != 200 or response.headers.get_content_type() not in {
                "text/html",
                "application/xhtml+xml",
            }:
                raise ValueError(
                    f"unusable public document HTTP {response.status}; no redirects"
                )
            raw = response.read(LIMIT + 1)
            if not 0 < len(raw) <= LIMIT:
                raise ValueError("document empty or exceeds 4 MiB")
            return raw, response.headers.get_content_charset() or "utf-8"
    finally:
        conn.close()
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def refresh(input_path, output_path, user_agent, *, fetch=download):
    if output_path.exists() or output_path.is_symlink():
        raise FileExistsError("choose a new output path")
    if (
        not user_agent
        or not user_agent.isascii()
        or len(user_agent) > 180
        or any(ord(c) < 32 or ord(c) == 127 for c in user_agent)
    ):
        raise ValueError("invalid identifying User-Agent")
    if input_path.stat().st_size > LIMIT:
        raise ValueError("input pack exceeds 4 MiB")
    sources = json.loads(input_path.read_text(encoding="utf-8"))
    if not isinstance(sources, list) or not 1 <= len(sources) <= 20:
        raise ValueError("expected 1–20 curated source records")
    ids = set()
    for source in sources:
        _public_url(source["url"])
        if (
            not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", source["id"])
            or source["id"] in ids
            or not isinstance(source["text"], str)
            or not source["text"].strip()
        ):
            raise ValueError("invalid source id or excerpt")
        ids.add(source["id"])
    records = []
    for src in sources:
        raw, encoding = fetch(src["url"], user_agent)
        parser = VisibleText()
        parser.feed(raw.decode(encoding))
        parser.close()
        excerpt = " ".join(src["text"].split())
        if excerpt not in " ".join("".join(parser.parts).split()):
            raise ValueError(
                f"{src['id']}: configured excerpt absent from visible text"
            )
        records.append(
            {
                "id": src["id"],
                "url": src["url"],
                "text": excerpt,
                "content_sha256": hashlib.sha256(raw).hexdigest(),
                "fetched_at": datetime.now(UTC).isoformat(),
            }
        )
    with tempfile.NamedTemporaryFile(dir=output_path.parent, delete=False) as tmp:
        staged = Path(tmp.name)
        try:
            tmp.write(
                (json.dumps(records, indent=2, ensure_ascii=False) + "\n").encode()
            )
            tmp.flush()
            os.fsync(tmp.fileno())
            os.link(staged, output_path)
        finally:
            staged.unlink(missing_ok=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("input", type=Path)
    cli.add_argument(
        "output", type=Path, help="new destination file; parent must exist"
    )
    cli.add_argument(
        "--user-agent",
        required=True,
        help="operator's organization and contact per source policy",
    )
    args = cli.parse_args()
    refresh(args.input, args.output, args.user_agent)
