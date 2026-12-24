# Copyright 2025 ecki
# SPDX-License-Identifier: Apache-2.0

"""
Collects the license texts of everything that is bundled into the Windows exe.

Usage: python packaging/collect_licenses.py OUTPUT PACKAGE[EXTRA]...

Follows the dependencies of the given packages as they are installed right now, and fails
if a license text is missing. Needs the "packaging" library, which comes with PyInstaller.
"""

import re
import sys
import sysconfig
from importlib.metadata import Distribution, distribution
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

LICENSE_FILE = re.compile(r"(licen[sc]e|copying|notice)", re.IGNORECASE)
SEPARATOR = "=" * 80


def find_distributions(requirements: list[str]) -> dict[str, Distribution]:
    found: dict[str, Distribution] = {}
    seen = set()
    queue = [Requirement(requirement) for requirement in requirements]
    while queue:
        requirement = queue.pop()
        name = canonicalize_name(requirement.name)
        key = (name, frozenset(requirement.extras))
        if key in seen:
            continue
        seen.add(key)
        found[name] = dist = distribution(name)
        for text in dist.requires or []:
            dependency = Requirement(text)
            extras = requirement.extras or {""}
            marker = dependency.marker
            if marker is None or any(marker.evaluate({"extra": extra}) for extra in extras):
                queue.append(dependency)
    return dict(sorted(found.items()))


def package_licenses(dist: Distribution) -> list[tuple[str, str]]:
    texts = []
    for file in dist.files or []:
        path = Path(str(dist.locate_file(file)))
        if LICENSE_FILE.search(file.name) and file.suffix not in (".py", ".pyc") and path.is_file():
            texts.append((str(file), path.read_text(encoding="utf-8", errors="replace")))
    return texts


def tkdnd_license(dist: Distribution) -> list[tuple[str, str]]:
    """tkinterdnd2 bundles the tkdnd library, whose license is only in its source files."""
    for file in dist.files or []:
        if file.name == "tkdnd.tcl":
            source = Path(str(dist.locate_file(file))).read_text(encoding="utf-8")
            header = source.split("package require")[0]
            if "hereby grant permission" in header:
                return [("tkdnd", header)]
    return []


def python_licenses() -> list[tuple[str, str]]:
    """On Windows, Python's own file also covers OpenSSL, Tcl/Tk and the other DLLs."""
    candidates = [
        Path(sys.base_prefix, "LICENSE.txt"),
        Path(sysconfig.get_path("stdlib"), "LICENSE.txt"),
    ]
    texts = [
        ("Python", path.read_text(encoding="utf-8", errors="replace"))
        for path in candidates
        if path.is_file()
    ][:1]
    for path in sorted(Path(sys.base_prefix, "tcl").glob("t*/license.terms")):
        texts.append((f"Tcl/Tk ({path.parent.name})", path.read_text(encoding="utf-8")))
    return texts


def main() -> int:
    output, *requirements = sys.argv[1:]
    sections = [(f"Python {sys.version.split()[0]}", python_licenses())]
    for name, dist in find_distributions(requirements).items():
        texts = package_licenses(dist)
        if name == "tkinterdnd2":
            extra = tkdnd_license(dist)
            texts = texts + extra if extra else []
        sections.append((f"{dist.metadata['Name']} {dist.version}", texts))

    missing = [title for title, texts in sections if not texts]
    if missing:
        print("Error: no license text found for", ", ".join(missing), file=sys.stderr)
        return 1

    lines = ["This program contains the following software. Their license texts follow.", ""]
    lines += [f"- {title}" for title, _ in sections]
    for title, texts in sections:
        # Some packages contain the same file twice.
        unique = {text.strip(): source for source, text in reversed(texts)}
        for text, source in reversed(unique.items()):
            lines += ["", SEPARATOR, f"{title}: {source}", SEPARATOR, "", text]
    Path(output).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(sections)} components:", ", ".join(title for title, _ in sections))
    return 0


if __name__ == "__main__":
    sys.exit(main())
