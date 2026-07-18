from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import platform
from datetime import datetime, timezone
from pathlib import Path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def tree_sha256(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            digest.update(f"symlink:{relative}\0{path.readlink()}\0".encode())
        elif path.is_file():
            digest.update(f"file:{relative}\0".encode())
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            digest.update(b"\0")
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path)
    parser.add_argument("--worker", type=Path)
    parser.add_argument("--rules", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--dmg", type=Path)
    parser.add_argument("--packaged-app", type=Path)
    parser.add_argument("--installed-app", type=Path)
    parser.add_argument("--release-output", type=Path)
    args = parser.parse_args()

    if args.release_output:
        if not all((args.dmg, args.packaged_app, args.installed_app)):
            parser.error("--release-output requires --dmg, --packaged-app, and --installed-app")
        packaged_hash = tree_sha256(args.packaged_app)
        installed_hash = tree_sha256(args.installed_app)
        if packaged_hash != installed_hash:
            raise SystemExit("installed app does not match packaged app")
        release_manifest = {
            "build_timestamp": datetime.now(timezone.utc).isoformat(),
            "dmg_sha256": sha256(args.dmg),
            "packaged_app_tree_sha256": packaged_hash,
            "installed_app_tree_sha256": installed_hash,
            "installed_app_matches_packaged_app": True,
        }
        args.release_output.parent.mkdir(parents=True, exist_ok=True)
        args.release_output.write_text(
            json.dumps(release_manifest, indent=2, sort_keys=True) + "\n"
        )
        return 0

    if not all((args.source, args.worker, args.rules, args.output)):
        parser.error("--source, --worker, --rules, and --output are required")
    rule_hashes = {
        path.name: sha256(path)
        for path in sorted(args.rules.glob("*.rule.json"))
    }
    try:
        nodriver_version = importlib.metadata.version("nodriver")
    except importlib.metadata.PackageNotFoundError:
        nodriver_version = "unknown"

    manifest = {
        "build_timestamp": datetime.now(timezone.utc).isoformat(),
        "python_version": platform.python_version(),
        "nodriver_version": nodriver_version,
        "worker_source_hash": sha256(args.source),
        "worker_executable_hash": sha256(args.worker),
        "provider_rule_hashes": rule_hashes,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
