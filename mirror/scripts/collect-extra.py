#!/usr/bin/env python3
"""Collect GitHub Actions logs and upstream Release/source artifacts.

Idempotent and additive: existing non-empty, valid files are reused.  It never
deletes files or GitHub Release assets.  Binary downloads go through a temporary
file and are atomically moved only after successful completion.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import zipfile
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


def run(cmd: list[str], timeout: int = 300) -> subprocess.CompletedProcess[str]:
    last: Exception | None = None
    for attempt in range(1, 5):
        try:
            p = subprocess.run(cmd, text=True, capture_output=True, timeout=timeout)
            if p.returncode == 0:
                return p
            err = (p.stderr or p.stdout or "").strip()
            retryable = any(x in err.lower() for x in (
                "rate limit", "http 429", "http 500", "http 502", "http 503",
                "http 504", "timeout", "connection reset", "temporarily unavailable"
            ))
            if not retryable or attempt == 4:
                raise RuntimeError(err[:1000])
        except subprocess.TimeoutExpired as e:
            last = e
            if attempt == 4:
                raise
        time.sleep(min(2 ** attempt, 20))
    raise RuntimeError(f"command failed: {last}")


def gh_json(path: str) -> Any:
    return json.loads(run(["gh", "api", path]).stdout)


def gh_token() -> str:
    # This environment's gh version does not provide `gh auth token`.  Parse the
    # token from status without printing it; callers only send it as an auth
    # header and never write it to a report.
    p = subprocess.run(
        ["gh", "auth", "status", "--hostname", "github.com", "--show-token"],
        text=True, capture_output=True, timeout=60,
    )
    text = p.stdout + "\n" + p.stderr
    m = re.search(r"Token:\s*(\S+)", text)
    if m:
        return m.group(1)
    # gh's git credential helper may still be available even when the token
    # cannot be displayed in this form.
    p2 = subprocess.run(
        ["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n",
        text=True, capture_output=True, timeout=60,
    )
    for line in p2.stdout.splitlines():
        if line.startswith("password="):
            return line.split("=", 1)[1].strip()
    raise RuntimeError("could not obtain GitHub token from gh status or git credential")


def download_url(url: str, dest: Path, token: str = "", accept: str = "*/*",
                 timeout: int = 300) -> dict[str, Any]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.is_file() and dest.stat().st_size > 0:
        return {
            "path": str(dest), "bytes": dest.stat().st_size,
            "sha256": sha256_file(dest), "cached": True,
        }

    tmp = dest.with_name(dest.name + ".part")
    last_error = ""
    for attempt in range(1, 5):
        try:
            headers = {"User-Agent": "mavo-full-mirror-collector/1.0"}
            if accept:
                headers["Accept"] = accept
            if token:
                headers["Authorization"] = f"Bearer {token}"
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp, tmp.open("wb") as out:
                shutil.copyfileobj(resp, out, length=1024 * 1024)
            if tmp.stat().st_size == 0:
                raise RuntimeError("downloaded zero bytes")
            os.replace(tmp, dest)
            return {
                "path": str(dest), "bytes": dest.stat().st_size,
                "sha256": sha256_file(dest), "cached": False,
                "content_type": resp.headers.get("Content-Type"),
            }
        except Exception as e:  # noqa: BLE001 - retry and record the final error
            last_error = f"{type(e).__name__}: {e}"
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            if attempt == 4:
                break
            time.sleep(min(2 ** attempt, 20))
    return {"path": str(dest), "bytes": 0, "sha256": None, "cached": False,
            "error": last_error}


def expected_digest(asset: dict[str, Any]) -> str | None:
    digest = asset.get("digest") or ""
    if digest.startswith("sha256:"):
        return digest.split(":", 1)[1].lower()
    return None


def collect_actions(
    root: Path,
    up: str,
    token: str,
    logs_name: str = "actions-logs",
    runs_name: str = "actions-runs.json",
    manifest_name: str = "actions-logs-manifest.json",
) -> dict[str, Any]:
    meta = root / "metadata"
    logs_dir = meta / logs_name
    logs_dir.mkdir(parents=True, exist_ok=True)
    runs = gh_json(f"repos/{up}/actions/runs?per_page=100").get("workflow_runs", [])
    (meta / runs_name).write_text(
        json.dumps({"generated_at": now_iso(), "total_count": len(runs),
                    "workflow_runs": runs}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    files: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for run_item in runs:
        run_id = run_item["id"]
        dest = logs_dir / f"{run_id}.zip"
        rec = {
            "run_id": run_id,
            "name": run_item.get("name"),
            "event": run_item.get("event"),
            "head_branch": run_item.get("head_branch"),
            "conclusion": run_item.get("conclusion"),
            "html_url": run_item.get("html_url"),
            "path": str(dest.relative_to(root)),
        }
        if dest.exists() and dest.stat().st_size > 0 and zipfile.is_zipfile(dest):
            rec.update({"bytes": dest.stat().st_size, "sha256": sha256_file(dest),
                        "cached": True, "ok": True})
        else:
            dl = download_url(
                f"https://api.github.com/repos/{up}/actions/runs/{run_id}/logs",
                dest, token=token, accept="",
            )
            rec.update(dl)
            # GitHub can return an empty 404 for jobs without logs.  A zero-byte
            # file is not treated as a successful archive.
            if dl.get("error"):
                rec["ok"] = False
                failed.append({"run_id": run_id, "error": dl["error"]})
            elif not zipfile.is_zipfile(dest):
                # Keep the response for diagnosis instead of deleting it.
                bad = dest.with_suffix(".non-zip.bin")
                if dest.exists():
                    os.replace(dest, bad)
                rec.update({"ok": False, "error": "response is not a valid zip archive",
                            "diagnostic_path": str(bad.relative_to(root))})
                failed.append({"run_id": run_id, "error": rec["error"]})
            else:
                rec["ok"] = True
        files.append(rec)

    report = {
        "generated_at": now_iso(), "total_runs": len(runs),
        "downloaded_or_cached": sum(x.get("ok") for x in files),
        "failed": failed, "files": files,
    }
    (meta / manifest_name).write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def collect_releases(root: Path, up: str, token: str) -> dict[str, Any]:
    meta = root / "metadata"
    assets_dir = root / "release-assets"
    source_dir = root / "tag-source"
    assets_dir.mkdir(parents=True, exist_ok=True)
    source_dir.mkdir(parents=True, exist_ok=True)

    releases = gh_json(f"repos/{up}/releases?per_page=100")
    (meta / "upstream-releases.json").write_text(
        json.dumps({"generated_at": now_iso(), "releases": releases},
                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    rows: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for rel in releases:
        tag = rel["tag_name"]
        safe_tag = tag.replace("/", "_")
        rel_dir = assets_dir / safe_tag
        rel_dir.mkdir(exist_ok=True)
        item: dict[str, Any] = {
            "id": rel["id"], "tag": tag, "name": rel.get("name"),
            "draft": rel.get("draft"), "prerelease": rel.get("prerelease"),
            "target_commitish": rel.get("target_commitish"),
            "html_url": rel.get("html_url"), "published_at": rel.get("published_at"),
            "assets": [], "source_tarball": None,
        }

        for asset in rel.get("assets") or []:
            name = asset["name"]
            dest = rel_dir / name
            expected = expected_digest(asset)
            dl = download_url(
                f"https://api.github.com/repos/{up}/releases/assets/{asset['id']}",
                dest, token=token, accept="application/octet-stream",
            )
            digest_match = None
            if dl.get("sha256") and expected:
                digest_match = (dl["sha256"] == expected)
                if not digest_match:
                    failed.append({
                        "tag": tag, "asset": name,
                        "error": f"sha256 mismatch expected={expected} actual={dl['sha256']}",
                    })
            if dl.get("error"):
                failed.append({"tag": tag, "asset": name, "error": dl["error"]})
            item["assets"].append({
                "id": asset["id"], "name": name, "size": asset.get("size"),
                "download_count": asset.get("download_count"),
                "browser_download_url": asset.get("browser_download_url"),
                "expected_sha256": expected, "digest_match": digest_match,
                "local_path": str(dest.relative_to(root)) if dest.exists() else None,
                **{k: v for k, v in dl.items() if k not in ("path",)},
            })

        source_dest = source_dir / f"mavo-{tag}.tar.gz"
        source_url = f"https://codeload.github.com/{up}/tar.gz/refs/tags/{tag}"
        src = download_url(source_url, source_dest, token=token,
                           accept="application/gzip")
        if src.get("error"):
            failed.append({"tag": tag, "source_tarball": source_url,
                            "error": src["error"]})
        item["source_tarball"] = {
            "url": source_url,
            "local_path": str(source_dest.relative_to(root)) if source_dest.exists() else None,
            **{k: v for k, v in src.items() if k != "path"},
        }
        rows.append(item)

    checksums = []
    for path in sorted(assets_dir.rglob("*")) + sorted(source_dir.glob("*")):
        if path.is_file() and path.suffix != ".part":
            checksums.append(f"{sha256_file(path)}  {path.relative_to(root)}")
    (assets_dir / "SHA256SUMS.txt").write_text("\n".join(checksums) + "\n",
                                              encoding="utf-8")

    report = {
        "generated_at": now_iso(), "upstream": up,
        "release_count": len(rows),
        "asset_count": sum(len(x["assets"]) for x in rows),
        "source_tarball_count": sum(x["source_tarball"].get("bytes", 0) > 0 for x in rows),
        "failed": failed, "releases": rows,
    }
    (meta / "release-assets-manifest.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--root", required=True)
    p.add_argument("--up", default="moluncn/mavo")
    p.add_argument("--actions", action="store_true")
    p.add_argument("--releases", action="store_true")
    p.add_argument("--actions-dir", default="actions-logs")
    p.add_argument("--runs-name", default="actions-runs.json")
    p.add_argument("--manifest-name", default="actions-logs-manifest.json")
    args = p.parse_args()

    root = Path(args.root).resolve()
    root.mkdir(parents=True, exist_ok=True)
    token = gh_token()
    output: dict[str, Any] = {"generated_at": now_iso()}
    if args.actions or not (args.actions or args.releases):
        output["actions"] = collect_actions(
            root, args.up, token,
            logs_name=args.actions_dir,
            runs_name=args.runs_name,
            manifest_name=args.manifest_name,
        )
    if args.releases or not (args.actions or args.releases):
        output["releases"] = collect_releases(root, args.up, token)
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
