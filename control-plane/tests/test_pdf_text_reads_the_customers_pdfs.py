"""Can this read the PDFs the customer sent?

The feature they asked for -- "write the brief from the actual files I
send as attachments" -- only works if the control plane can READ the
files. Their files are PDFs, and there is no PDF library in the image.

So this runs the reader over the two LumiGreet documents and prints
what came out. The test is not "does it run": it is "is the text the
document's own words".
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import pdf_text  # noqa: E402

FILES = [
    Path.home() / ".minimax" / "v2" / "assets" / "2026" / "10" / "27"
    / "13-38-33-317-asset_20261027-133833-317_a7e7b5cb1f36_ad7117f0-LumiGreet Implementation Plan.pdf",
    Path.home() / ".minimax" / "v2" / "assets" / "2026" / "10" / "27"
    / "13-38-33-320-asset_20261027-133833-320_80763e3fd6c1_5bd367be-LumiGreet Product and Business Overview.pdf",
]

for path in FILES:
    print("=" * 70)
    print(path.name)
    if not path.is_file():
        print("   MISSING: %s" % path)
        continue
    data = path.read_bytes()
    text = pdf_text.extract_text(data)
    print("   bytes: %d   text chars: %d" % (len(data), len(text)))
    print("   --- the first 900 characters ---")
    print(text[:900])
    print()
