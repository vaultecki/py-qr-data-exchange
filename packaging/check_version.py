# Copyright 2025 ecki
# SPDX-License-Identifier: Apache-2.0

"""
Checks that all places that contain the version agree.

Usage: python packaging/check_version.py [tag]
"""

import sys
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
METAINFO = ROOT / "packaging/flatpak/io.github.vaultecki.PyQRDataExchange.metainfo.xml"


def main() -> int:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    release = ET.parse(METAINFO).find("releases/release")
    versions = {
        "pyproject.toml": project["version"],
        METAINFO.name: release.get("version") if release is not None else None,
    }
    if len(sys.argv) > 1:
        versions["git tag"] = sys.argv[1].removeprefix("v")

    for source, version in versions.items():
        print(f"{source}: {version}")
    if len(set(versions.values())) != 1:
        print("Error: the versions differ, update them before tagging.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
