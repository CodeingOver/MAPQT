#!/usr/bin/env python3
"""Validate MaaFramework resource bundles and verify no incompatible regex escapes exist."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import List

from maa.resource import Resource
from maa.tasker import LoggingLevelEnum, Tasker

# boost::regex used by MaaFramework rejects JavaScript-style \uXXXX Unicode escapes
UNICODE_ESCAPE_RE = re.compile(r"\\u[0-9a-fA-F]{4}")


def check_json_syntax_and_regex(dirs: List[Path]) -> bool:
    ok = True
    for base_dir in dirs:
        pipeline_dir = base_dir / "pipeline"
        if not pipeline_dir.is_dir():
            continue
        for json_file in sorted(pipeline_dir.rglob("*.json")):
            raw = json_file.read_text(encoding="utf-8")
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                print(f"[ERROR] Invalid JSON in {json_file}: {exc}")
                ok = False
                continue

            if not isinstance(data, dict):
                print(f"[ERROR] Pipeline root must be an object in {json_file}")
                ok = False
                continue

            for node_name, node_body in data.items():
                if not isinstance(node_body, dict):
                    continue
                expected = node_body.get("expected")
                if expected is None and isinstance(node_body.get("recognition"), dict):
                    expected = node_body["recognition"].get("param", {}).get("expected")
                values = expected if isinstance(expected, list) else ([expected] if isinstance(expected, str) else [])
                for pattern in values:
                    if isinstance(pattern, str) and UNICODE_ESCAPE_RE.search(pattern):
                        print(
                            f"[ERROR] {json_file} -> node '{node_name}': "
                            f"boost::regex does not support \\uXXXX escape in pattern {pattern!r}"
                        )
                        ok = False
    # Guard against DirectHit nodes placed inside multi-element next[] lists
    # (which would short-circuit MaaFramework polling on frame 1 instead of waiting for timeout).
    all_nodes: dict[str, dict] = {}
    for base_dir in dirs:
        pipeline_dir = base_dir / "pipeline"
        if not pipeline_dir.is_dir():
            continue
        for json_file in sorted(pipeline_dir.rglob("*.json")):
            try:
                data = json.loads(json_file.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict):
                for k, v in data.items():
                    if isinstance(v, dict):
                        merged = dict(all_nodes.get(k, {}))
                        merged.update(v)
                        all_nodes[k] = merged
    direct_hits = {k for k, v in all_nodes.items() if v.get("recognition") == "DirectHit"}
    for node_name, node_body in all_nodes.items():
        nx = node_body.get("next")
        if isinstance(nx, list) and len(nx) > 1:
            dh = [item for item in nx if item in direct_hits]
            if dh:
                print(
                    f"[ERROR] node '{node_name}': DirectHit node(s) {dh} inside multi-item next={nx} "
                    "will short-circuit polling on frame 1; move fallback to on_error instead."
                )
                ok = False
    return ok


def check_bundles(dirs: List[Path]) -> bool:
    resource = Resource()
    print(f"Checking {len(dirs)} resource directories...")
    for directory in dirs:
        print(f"Loading bundle: {directory}")
        status = resource.post_bundle(directory).wait().status
        if not status.succeeded:
            print(f"[ERROR] Failed to load bundle: {directory}")
            return False
    print("All resource directories loaded cleanly.")
    return True


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python3 tools/ci/check_resource.py <base_dir> [overlay_dir ...]")
        sys.exit(1)

    dirs = [Path(arg) for arg in sys.argv[1:]]
    for d in dirs:
        if not d.is_dir():
            print(f"[ERROR] Directory not found: {d}")
            sys.exit(1)

    Tasker.set_stdout_level(LoggingLevelEnum.All)

    if not check_json_syntax_and_regex(dirs):
        sys.exit(1)
    if not check_bundles(dirs):
        sys.exit(1)


if __name__ == "__main__":
    main()
