#!/usr/bin/env python3
"""Package MAPQT resources (and optionally MaaFramework desktop binaries) into install/."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from configure import configure_ocr_model

ROOT_DIR = SCRIPT_DIR.parent
INSTALL_DIR = ROOT_DIR / "install"


def install_deps() -> None:
    deps_bin = ROOT_DIR / "deps" / "bin"
    if not deps_bin.is_dir():
        raise FileNotFoundError(
            f"MaaFramework binaries not found at {deps_bin}. "
            "Pass --resource-only for Android/resource packaging."
        )
    shutil.copytree(
        deps_bin,
        INSTALL_DIR,
        ignore=shutil.ignore_patterns(
            "*MaaDbgControlUnit*",
            "*MaaThriftControlUnit*",
            "*MaaWin32ControlUnit*",
            "*MaaRpc*",
            "*MaaHttp*",
        ),
        dirs_exist_ok=True,
    )
    agent_bin = ROOT_DIR / "deps" / "share" / "MaaAgentBinary"
    if agent_bin.is_dir():
        shutil.copytree(agent_bin, INSTALL_DIR / "MaaAgentBinary", dirs_exist_ok=True)


def install_resource(version: str) -> None:
    configure_ocr_model()

    if INSTALL_DIR.exists():
        shutil.rmtree(INSTALL_DIR)
    INSTALL_DIR.mkdir(parents=True, exist_ok=True)

    shutil.copytree(
        ROOT_DIR / "assets" / "resource",
        INSTALL_DIR / "resource",
        dirs_exist_ok=True,
    )

    locales_dir = ROOT_DIR / "assets" / "locales"
    if locales_dir.is_dir():
        shutil.copytree(
            locales_dir,
            INSTALL_DIR / "locales",
            dirs_exist_ok=True,
        )

    interface_dst = INSTALL_DIR / "interface.json"
    shutil.copy2(ROOT_DIR / "assets" / "interface.json", interface_dst)
    interface = json.loads(interface_dst.read_text(encoding="utf-8"))
    interface["version"] = version
    interface_dst.write_text(
        json.dumps(interface, ensure_ascii=False, indent=4) + "\n",
        encoding="utf-8",
    )


def install_chores() -> None:
    INSTALL_DIR.mkdir(parents=True, exist_ok=True)
    for filename in ("README.md", "LICENSE"):
        src = ROOT_DIR / filename
        if src.is_file():
            shutil.copy2(src, INSTALL_DIR / filename)


def main() -> None:
    args = sys.argv[1:]
    resource_only = "--resource-only" in args
    positional = [a for a in args if a != "--resource-only"]
    version = positional[0] if positional else "v0.1.0"

    install_resource(version)
    if not resource_only:
        install_deps()
    install_chores()

    print(f"Installed MAPQT ({version}) to {INSTALL_DIR} successfully.")


if __name__ == "__main__":
    main()
