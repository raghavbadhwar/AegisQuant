"""Start the browser test server against an isolated synthetic filing archive."""

import os
import runpy
from pathlib import Path

from apps.terminal_api import main


def start() -> None:
    archive = Path(os.environ["AEGIS_TERMINAL_STATE"]) / "pit"
    repo = Path(__file__).resolve().parents[3]
    fixture = runpy.run_path(str(repo / "tests/pit_data/test_filing_review.py"))
    fixture["_capture"](archive, fixture["OLD"], 2024)
    fixture["_capture"](archive, fixture["NEW"], 2025)
    os.environ["AEGIS_PIT_ARCHIVE"] = str(archive)
    os.environ["AEGIS_DESK_ARCHIVE_KIND"] = "synthetic"
    os.environ.pop("AEGIS_DESK_MODEL", None)
    main()


if __name__ == "__main__":
    start()
