#!/usr/bin/env python3
"""Publish upstream mavo releases and verified source archives to the mirror.

Only creates missing target releases/assets.  Existing assets are checked by
size and SHA-256; a mismatch is preserved under a conflict name instead of
being overwritten.  No release or asset is deleted.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def run(cmd: list[str], binary: bool = False, timeout: int = 600,
        check: bool = True) -> subprocess.CompletedProcess:
    last: Exception | None = None
    for attempt in range(1, 5):
        try:
            p = subprocess.run(
                cmd,
                capture_output=True,
                timeout=timeout,
                text=not binary,
            )
            if p.returncode == 0 or not check:
                return p
            err = (p.stderr or p.stdout or b"").decode("utf-8", "replace") if binary \
                else (p.stderr or p.stdout or "")
            retryable = any(x in err.lower() for x in (
                "rate limit", "http 429", "http 500", "http 502", "http 503",
                "http 504", "timeout", "connection reset", "temporarily unavailable",
            ))
            if not retryable or attempt == 4:
                raise RuntimeError(f"{' '.join(cmd[:4])} failed: {err[:1200]}")
        except subprocess.TimeoutExpired as e:
            last = e
            if attempt == 4:
                raise
        time.sleep(min(2 ** attempt, 20))
    raise RuntimeError(f"command failed: {last}")


def gh_json(cmd: list[str]) -> Any:
    return json.loads(run(cmd).stdout)


def target_release(target: str, tag: str) -> dict[str, Any] | None:
    p = run([
        "gh", "api", f"repos/{target}/releases/tags/{tag}",
    ], check=False)
    if p.returncode != 0:
        return None
    return json.loads(p.stdout)


def download_remote_asset(target: str, asset_id: int, dest: Path) -> str:
    p = run([
        "gh", "api", "-H", "Accept: application/octet-stream",
        f"repos/{target}/releases/assets/{asset_id}",
    ], binary=True, timeout=600)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".verify-part")
    tmp.write_bytes(p.stdout)
    if tmp.stat().st_size == 0:
        raise RuntimeError(f"downloaded empty asset {asset_id}")
    tmp.replace(dest)
    return sha256_file(dest)


def wait_for_release(target: str, tag: str, attempts: int = 20) -> dict[str, Any] | None:
    for i in range(attempts):
        release = target_release(target, tag)
        if release:
            return release
        if i < attempts - 1:
            time.sleep(2)
    return None


def ensure_release(target: str, rel: dict[str, Any], notes_dir: Path) -> dict[str, Any]:
    tag = rel["tag"]
    existing = target_release(target, tag)
    tag_notes_dir = notes_dir / tag
    tag_notes_dir.mkdir(parents=True, exist_ok=True)
    notes_path = tag_notes_dir / "UPSTREAM-RELEASE-NOTES.md"
    body = rel.get("body") or ""
    notes_path.write_text(body, encoding="utf-8")
    # Preserve the older per-tag filename used by the first idempotent run as
    # well; it is a local copy and does not delete any uploaded asset.
    legacy_path = notes_dir / f"{tag}.md"
    if not legacy_path.exists():
        legacy_path.write_text(body, encoding="utf-8")

    if existing:
        return existing

    title = rel.get("name") or tag
    target_commitish = rel.get("target_commitish") or "main"
    cmd = [
        "gh", "release", "create", tag, "--repo", target,
        "--title", title, "--notes-file", str(notes_path),
        "--target", target_commitish,
    ]
    if rel.get("prerelease"):
        cmd.append("--prerelease")
    if rel.get("draft"):
        cmd.append("--draft")
    try:
        run(cmd, timeout=300)
    except RuntimeError as e:
        # A tag can exist and a concurrent workflow/request can create the
        # release between view and create.  Fetch it instead of failing.
        if "already exists" not in str(e).lower():
            raise
    created = wait_for_release(target, tag)
    if not created:
        raise RuntimeError(f"release {tag} was not found after creation")
    return created


def upload_missing(
    target: str,
    tag: str,
    local: Path,
    remote_assets: dict[str, dict[str, Any]],
    expected_sha: str | None,
    verify_dir: Path,
    conflicts_dir: Path,
) -> dict[str, Any]:
    name = local.name
    remote = remote_assets.get(name)
    result = {
        "name": name, "local_path": str(local), "bytes": local.stat().st_size,
        "sha256": sha256_file(local), "action": "unknown",
    }

    preserved_name = f"{local.stem}.{result['sha256'][:12]}{local.suffix}"
    preserved_existing = remote_assets.get(preserved_name)
    if preserved_existing:
        preserved_digest = (preserved_existing.get("digest") or "").lower()
        if preserved_digest.startswith("sha256:"):
            preserved_digest = preserved_digest.split(":", 1)[1]
        if preserved_digest == result["sha256"] or (
            int(preserved_existing.get("size") or 0) == local.stat().st_size
        ):
            result.update(
                action="skipped-existing-preserved-original",
                upload_name=preserved_name,
                remote_id=preserved_existing.get("id"),
                remote_size=preserved_existing.get("size"),
                remote_sha256=preserved_digest or result["sha256"],
                warning=(
                    "CI-generated asset with the original filename differs; "
                    "the verified upstream file is preserved under a hash-suffixed name"
                ),
            )
            return result

    if remote:
        remote_size = int(remote.get("size") or 0)
        remote_digest = (remote.get("digest") or "").lower()
        if remote_digest.startswith("sha256:"):
            remote_digest = remote_digest.split(":", 1)[1]
        matches = (
            remote_size == local.stat().st_size
            and (not expected_sha or remote_digest == expected_sha)
        )
        if not matches and remote_size == local.stat().st_size:
            verify_path = verify_dir / name
            actual_remote_sha = download_remote_asset(
                target, remote["id"], verify_path
            )
            matches = actual_remote_sha == result["sha256"]
        else:
            matches = matches and bool(remote_digest) and remote_digest == result["sha256"]

        if matches:
            result.update(action="skipped-existing-verified",
                         remote_id=remote.get("id"), remote_size=remote_size,
                         remote_sha256=remote_digest or None)
            return result

        # Never replace a divergent remote asset.  Preserve the local copy with
        # a content-derived name and upload it as an additional artifact.
        conflicts_dir.mkdir(parents=True, exist_ok=True)
        preserved = conflicts_dir / f"{local.stem}.{result['sha256'][:12]}{local.suffix}"
        shutil.copy2(local, preserved)
        result.update(
            action="conflict-preserved-and-uploaded-as-new-name",
            original_remote_name=name,
            original_remote_id=remote.get("id"),
            preserved_local_path=str(preserved),
            upload_name=preserved.name,
            warning=(
                f"remote asset {name} differs from local archive; "
                "original was not overwritten"
            ),
        )
        upload_path = preserved
    else:
        upload_path = local
        result["upload_name"] = name

    p = run([
        "gh", "release", "upload", tag, str(upload_path),
        "--repo", target,
    ], timeout=600, check=False)
    if p.returncode != 0:
        err = (p.stderr or p.stdout or "").decode("utf-8", "replace") if isinstance(p.stderr, bytes) else str(p.stderr or p.stdout)
        # A concurrent/idempotent rerun may race and upload the same name.
        if "already exists" in err.lower() or "existing asset" in err.lower():
            result.update(action="skipped-existing-during-upload", error=err[:500])
            return result
        raise RuntimeError(f"upload failed for {tag}/{upload_path.name}: {err[:800]}")

    result.update(action="uploaded", remote_id=None)
    return result


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--up", default="moluncn/mavo")
    ap.add_argument("--target", default="Xihuan520/mavo")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    meta = root / "metadata"
    verify_dir = root / "release-remote-verify"
    conflicts_dir = root / "release-conflicts"
    notes_dir = meta / "release-notes"
    verify_dir.mkdir(parents=True, exist_ok=True)
    conflicts_dir.mkdir(parents=True, exist_ok=True)

    releases = json.loads((meta / "upstream-releases.json").read_text("utf-8"))["releases"]
    publish_rows: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []

    for upstream_rel in releases:
        tag = upstream_rel.get("tag") or upstream_rel["tag_name"]
        normalized_rel = {**upstream_rel, "tag": tag}
        try:
            target_rel = ensure_release(args.target, normalized_rel, notes_dir)
            notes_path = notes_dir / tag / "UPSTREAM-RELEASE-NOTES.md"
            remote_assets = {
                a["name"]: a for a in target_rel.get("assets", [])
                if isinstance(a, dict)
            }
            local_manifest = json.loads(
                (meta / "release-assets-manifest.json").read_text("utf-8")
            )
            local_rel = next(x for x in local_manifest["releases"] if x["tag"] == tag)
            uploads: list[dict[str, Any]] = []

            for asset in local_rel["assets"]:
                local_path = root / asset["local_path"]
                rec = upload_missing(
                    args.target, tag, local_path, remote_assets,
                    asset.get("expected_sha256"), verify_dir, conflicts_dir,
                )
                uploads.append(rec)
                if rec.get("warning"):
                    warnings.append({"tag": tag, "asset": asset["name"],
                                     "warning": rec["warning"],
                                     "action": rec.get("action")})

            src = local_rel["source_tarball"]
            if src.get("bytes", 0) > 0:
                src_path = root / src["local_path"]
                # GitHub automatically exposes source archives with a standard
                # name; use a distinct name so manual verification copies do not
                # collide with that generated asset.
                named_src = root / "tag-source" / f"mavo-{tag}-source-archive.tar.gz"
                if not named_src.exists():
                    shutil.copy2(src_path, named_src)
                remote_assets = {
                    a["name"]: a for a in
                    target_release(args.target, tag).get("assets", [])
                    if isinstance(a, dict)
                }
                src_rec = upload_missing(
                    args.target, tag, named_src, remote_assets,
                    src.get("sha256"), verify_dir, conflicts_dir,
                )
                uploads.append(src_rec)

            # Preserve the exact upstream release note text as a separate file.
            # CI-generated releases may have a different generated body, so do
            # not overwrite their body or any of their binary assets.
            notes_rec = upload_missing(
                args.target, tag, notes_path, remote_assets,
                None, verify_dir, conflicts_dir,
            )
            uploads.append(notes_rec)

            final = target_release(args.target, tag)
            publish_rows.append({
                "tag": tag,
                "target_release_id": final.get("id") if final else None,
                "url": (final.get("html_url") or final.get("url")) if final else None,
                "target_assets": [a.get("name") for a in (final or {}).get("assets", [])],
                "uploads": uploads,
            })
        except Exception as e:  # noqa: BLE001 - record and continue other tags
            failures.append({"tag": tag, "error": str(e)[:1500]})
            publish_rows.append({"tag": tag, "error": str(e)[:1500]})

    report = {
        "generated_at": now_iso(),
        "upstream": args.up,
        "target": args.target,
        "release_count": len(publish_rows),
        "failures": failures,
        "warnings": warnings,
        "releases": publish_rows,
    }
    out = meta / "release-publish-report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf-8")

    # Stable checksums of the manually preserved original files and source
    # archives.  The per-release SHA256SUMS already covers these paths too.
    checksums = []
    for p in sorted((root / "release-assets").rglob("*")):
        if p.is_file() and p.name != "SHA256SUMS.txt":
            checksums.append(f"{sha256_file(p)}  {p.relative_to(root)}")
    for p in sorted((root / "tag-source").glob("mavo-*-source-archive.tar.gz")):
        checksums.append(f"{sha256_file(p)}  {p.relative_to(root)}")
    (meta / "release-publish-SHA256SUMS.txt").write_text(
        "\n".join(checksums) + "\n", "utf-8")

    print(json.dumps({
        "releases": len(publish_rows),
        "failures": len(failures),
        "warnings": len(warnings),
        "report": str(out),
    }, ensure_ascii=False, indent=2))
    if failures:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
