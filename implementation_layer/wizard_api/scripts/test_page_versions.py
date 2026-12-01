"""Write wizard_api/services/test_page_versions.py: every test page the wizard has written.

The package check accepts an ``app.py`` or ``ui/index.html`` only if it is a page the
wizard wrote. A package keeps the page it was generated with, so after an upgrade
its page is an earlier version of the template, and that is still the wizard's own.
This lists the SHA-256 of every version of the two templates in the history of the
current branch, with line ends as LF, as the check compares them.

Run it from the repository root after changing either template, and commit the file
it writes:

    python implementation_layer/wizard_api/scripts/test_page_versions.py

To stop accepting a version (one with a fault that must not run again), delete its
line from the written file, and say why in the commit.
"""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TEMPLATES = {
    "app.py": "implementation_layer/solution_wizard/templates/poc/_common/app.py.tmpl",
    "ui/index.html": "implementation_layer/solution_wizard/templates/poc/_common/ui/index.html",
}
OUT = ROOT / "implementation_layer/wizard_api/wizard_api/services/test_page_versions.py"


def _git(*args: str) -> bytes:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True).stdout


def versions(path: str) -> dict[str, str]:
    """SHA-256 of each version of ``path`` in HEAD's history -> the first commit and date."""
    found: dict[str, str] = {}
    log = _git("log", "--reverse", "--format=%h %ad", "--date=short", "HEAD", "--", path)
    for line in log.decode().splitlines():
        commit, day = line.split()
        try:
            data = _git("show", f"{commit}:{path}")
        except subprocess.CalledProcessError:
            continue  # the commit removed the file
        digest = hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()
        found.setdefault(digest, f"{commit} {day}")
    return found


def main() -> None:
    lines = [
        '"""Every test page the wizard has written, by SHA-256 with LF line ends.',
        "",
        "Written by scripts/test_page_versions.py; run it after changing a page template.",
        "A package's app.py or ui/index.html passes the package check when it is one of",
        "these (poc_service._test_page_problems). The comment is the first commit and day",
        'of each version.',
        '"""',
        "",
        "TEST_PAGE_VERSIONS: dict[str, frozenset[str]] = {",
    ]
    for relative, path in TEMPLATES.items():
        lines.append(f'    "{relative}": frozenset(')
        lines.append("        {")
        for digest, origin in versions(path).items():
            lines.append(f'            "{digest}",  # {origin}')
        lines.append("        }")
        lines.append("    ),")
    lines.append("}")
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
