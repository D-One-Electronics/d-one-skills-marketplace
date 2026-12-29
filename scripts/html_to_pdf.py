#!/usr/bin/env python3
"""HTML -> PDF with WeasyPrint when installed, otherwise Chrome/Chromium headless.

Usage:
    python3 html_to_pdf.py input.html output.pdf
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def chrome_bin():
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome"):
        p = shutil.which(name)
        if p:
            return p
    mac = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if mac.exists():
        return str(mac)
    return None


def html_to_pdf(html_path, output_path):
    html_path = str(Path(html_path).resolve())
    output_path = str(Path(output_path).resolve())
    try:
        from weasyprint import HTML
        HTML(filename=html_path).write_pdf(output_path)
        return "weasyprint"
    except Exception:
        pass
    chrome = chrome_bin()
    if not chrome:
        raise SystemExit(
            "PDF conversion needs WeasyPrint or Chrome/Chromium. "
            "Install weasyprint, or install Google Chrome and retry. "
            f"HTML is at {html_path}"
        )
    subprocess.run(
        [chrome, "--headless", "--disable-gpu", "--no-pdf-header-footer",
         f"--print-to-pdf={output_path}", Path(html_path).as_uri()],
        check=True, capture_output=True,
    )
    return "chrome-headless"


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("Usage: html_to_pdf.py input.html output.pdf")
    engine = html_to_pdf(sys.argv[1], sys.argv[2])
    print(f"PDF written ({engine}): {sys.argv[2]}")
