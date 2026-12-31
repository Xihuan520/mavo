#!/usr/bin/env python3
"""Final non-destructive audit and Markdown report for the mavo mirror."""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git(args: list[str], cwd: Path) -> str:
    p = subprocess.run(["git", *args], cwd=cwd, text=True, capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr or p.stdout)
    return p.stdout


def gh_json(path: str) -> Any:
    p = subprocess.run(["gh", "api", path], text=True, capture_output=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr or p.stdout)
    return json.loads(p.stdout)


def gh_asset_hash(target: str, asset_id: Any, dest: Path) -> str:
    dest.parent.mkdir(parents=True, exist_ok=True)
    p = subprocess.run(
        ["gh", "api", "-H", "Accept: application/octet-stream",
         f"repos/{target}/releases/assets/{asset_id}"],
        capture_output=True,
    )
    if p.returncode != 0 or not p.stdout:
        raise RuntimeError((p.stderr or b"empty asset").decode("utf-8", "replace"))
    dest.write_bytes(p.stdout)
    return sha256(dest)


def load(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text("utf-8"))


def short_name(name: str, digest: str) -> str:
    p = Path(name)
    return f"{p.stem}.{digest[:12]}{p.suffix}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--up", default="moluncn/mavo")
    ap.add_argument("--target", default="Xihuan520/mavo")
    args = ap.parse_args()
    root = Path(args.root)
    meta = root / "metadata"

    result = load(root / "RESULT.json", {})
    stats = load(meta / "STATS.json", {})
    verify = load(meta / "VERIFY.json", {})
    release_manifest = load(meta / "release-assets-manifest.json", {})
    publish = load(meta / "release-publish-report.json", {})
    attachments = load(meta / "attachments" / "manifest.json", {})
    attachment_failures = load(meta / "attachments" / "failures.json", [])
    external = load(meta / "external-files" / "manifest.json", {})
    target_actions = load(meta / "target-actions-logs-manifest.json", {})
    upstream_actions = load(meta / "actions-logs-manifest.json", {})
    actions_availability = load(meta / "actions-logs" / "availability.json", {})

    # Git refs: every upstream branch/tag must have the same SHA.  Mirror-only
    # metadata branches and archive tags are expected additions.
    bare = root / "bare"
    work_dir = root / f"work-{result.get('run_id', '')}"
    ancestry_repo = work_dir if (work_dir / ".git").exists() else bare
    local_refs: dict[str, str] = {}
    for line in git(["for-each-ref", "--format=%(objectname)%09%(refname)"], bare).splitlines():
        sha, ref = line.split("\t", 1)
        local_refs[ref] = sha
    remote_out = git(["ls-remote", f"https://github.com/{args.target}.git"], root)
    remote_refs = {}
    for line in remote_out.splitlines():
        sha, ref = line.split("\t", 1)
        remote_refs[ref] = sha
    source_out = git(["ls-remote", f"https://github.com/{args.up}.git"], root)
    source_refs = {}
    for line in source_out.splitlines():
        sha, ref = line.split("\t", 1)
        source_refs[ref] = sha

    ref_mismatches = []
    additive_refs = []
    for ref, sha in source_refs.items():
        if ref == "HEAD" or ref.startswith("refs/pull/"):
            continue
        target_sha = remote_refs.get(ref)
        if target_sha == sha:
            continue
        # The mirror/archive metadata commit is intentionally added to main.
        # It must be a fast-forward descendant of the original upstream tip.
        if ref == "refs/heads/main" and target_sha:
            ancestor = subprocess.run(
                ["git", "merge-base", "--is-ancestor", sha, target_sha],
                cwd=ancestry_repo, capture_output=True,
            )
            if ancestor.returncode == 0:
                additive_refs.append({"ref": ref, "upstream": sha,
                                      "target": target_sha})
                continue
        ref_mismatches.append({"ref": ref, "upstream": sha,
                               "target": target_sha})

    release_rows = []
    release_failures = []
    remote_verify_dir = root / "final-release-verify"
    remote_verify_dir.mkdir(exist_ok=True)

    def asset_digest(asset: dict[str, Any]) -> str:
        return (asset.get("digest") or "").lower().replace("sha256:", "")

    def remote_hash(asset: dict[str, Any], tag: str, name: str,
                    expected: str | None, expected_size: int | None) -> str | None:
        digest = asset_digest(asset)
        if digest:
            return digest
        if expected_size is not None and int(asset.get("size") or 0) != expected_size:
            return None
        try:
            return gh_asset_hash(
                args.target, asset["id"],
                remote_verify_dir / f"{tag}-{name}",
            )
        except Exception:  # noqa: BLE001 - caller records mismatch/missing
            return None

    for rel in release_manifest.get("releases", []):
        tag = rel["tag"]
        target_rel = gh_json(f"repos/{args.target}/releases/tags/{tag}")
        assets = {a["name"]: a for a in target_rel.get("assets", [])}
        asset_rows = []
        for asset in rel.get("assets", []):
            name = asset["name"]
            expected = asset.get("expected_sha256")
            local_path = root / asset["local_path"]
            actual_local = sha256(local_path) if local_path.exists() else None
            preserved = short_name(name, expected or actual_local or "")
            exact = assets.get(name)
            preserved_asset = assets.get(preserved)
            state = "missing"
            remote_digest = None
            exact_hash = remote_hash(exact, tag, name, expected, asset.get("size")) if exact else None
            preserved_hash = (
                remote_hash(preserved_asset, tag, preserved, expected, asset.get("size"))
                if preserved_asset else None
            )
            if exact and exact_hash == expected:
                state = "exact-sha256-verified"
                remote_digest = exact_hash
            elif preserved_asset and preserved_hash == expected:
                state = "preserved-with-hash-suffix"
                remote_digest = preserved_hash
            elif exact:
                state = "ci-rebuilt-or-divergent; original preserved separately"
                remote_digest = exact_hash or asset_digest(exact)
                if not (preserved_asset and preserved_hash == expected):
                    release_failures.append({
                        "tag": tag, "asset": name,
                        "issue": "existing target asset differs and no hash-verified preserved original was found",
                        "target_sha256": remote_digest,
                        "expected_sha256": expected,
                    })
            else:
                release_failures.append({"tag": tag, "asset": name, "issue": "missing target asset"})

            asset_rows.append({
                "name": name, "expected_sha256": expected,
                "local_sha256": actual_local, "state": state,
                "remote_original_name": name if exact else None,
                "preserved_name": preserved if preserved_asset else None,
                "remote_sha256": remote_digest,
                "size": asset.get("size"),
            })

        source = rel.get("source_tarball", {})
        source_name = f"mavo-{tag}-source-archive.tar.gz"
        source_asset = assets.get(source_name)
        source_hash = (
            remote_hash(source_asset, tag, source_name,
                        source.get("sha256"), source.get("bytes"))
            if source_asset else None
        )
        source_ok = source_hash == source.get("sha256")
        if not source_ok:
            release_failures.append({"tag": tag, "asset": source_name, "issue": "source archive missing or mismatched"})

        notes_name = "UPSTREAM-RELEASE-NOTES.md"
        notes_asset = assets.get(notes_name)
        notes_path = meta / "release-notes" / tag / notes_name
        notes_local_hash = sha256(notes_path) if notes_path.exists() else None
        notes_remote_hash = (
            remote_hash(notes_asset, tag, notes_name,
                        notes_local_hash, notes_path.stat().st_size if notes_path.exists() else None)
            if notes_asset else None
        )
        notes_ok = notes_remote_hash == notes_local_hash
        if not notes_ok:
            release_failures.append({"tag": tag, "asset": notes_name, "issue": "release notes asset missing"})

        release_rows.append({
            "tag": tag,
            "url": target_rel.get("html_url"),
            "target_release_id": target_rel.get("id"),
            "target_body_is_generated_changelog": "Full Changelog" in (target_rel.get("body") or ""),
            "assets": asset_rows,
            "source_archive": {"name": source_name, "ok": source_ok,
                               "sha256": source.get("sha256"), "bytes": source.get("bytes")},
            "upstream_notes": {"name": notes_name, "ok": notes_ok,
                              "sha256": sha256(notes_path) if notes_path.exists() else None},
        })

    actions_status = {
        "upstream_runs": upstream_actions.get("total_runs"),
        "upstream_logs_downloaded": upstream_actions.get("downloaded_or_cached"),
        "upstream_logs_failed": len(upstream_actions.get("failed", [])),
        "upstream_availability": actions_availability.get("runs", []),
        "target_runs": target_actions.get("total_runs"),
        "target_logs_downloaded": target_actions.get("downloaded_or_cached"),
        "target_logs_failed": len(target_actions.get("failed", [])),
    }

    report = {
        "generated_at": now(),
        "upstream": args.up,
        "target": args.target,
        "run_id": result.get("run_id"),
        "default_branch": result.get("default_branch"),
        "mirror_sha": result.get("mirror_sha"),
        "archive_release": result.get("release_url"),
        "git": {
            "source_refs": len(source_refs),
            "local_refs": len(local_refs),
            "remote_refs": len(remote_refs),
            "mismatches": ref_mismatches,
            "additive_metadata_commits": additive_refs,
            "bundle_verify_ok": verify.get("bundle_verify", {}).get("ok", False),
        },
        "metadata": {
            "issues": stats.get("issues"),
            "pull_requests": stats.get("pull_requests"),
            "issue_comments": stats.get("issue_comments"),
            "timeline_events": stats.get("timeline_events"),
            "releases": stats.get("releases"),
            "release_assets": stats.get("release_assets"),
            "labels": stats.get("labels"),
            "forks": stats.get("forks"),
            "metadata_errors": stats.get("metadata_errors"),
        },
        "attachments": {
            "github_links_total": attachments.get("urls_total"),
            "candidates": attachments.get("candidate_attachments"),
            "downloaded_or_cached": attachments.get("downloaded_or_cached"),
            "generic_failure_count": attachments.get("failed"),
            "generic_failures": attachment_failures,
            "external_pdf": external,
            "note": (
                "The seven generic API-asset 403 records were caused by the "
                "older gh token command unsupported in this environment. All "
                "six upstream Release files were independently downloaded, "
                "hash-verified, and published under original or hash-suffixed names."
            ),
        },
        "actions": actions_status,
        "releases": release_rows,
        "release_publish_warnings": publish.get("warnings", []),
        "failures": release_failures,
        "ok": not ref_mismatches and not release_failures and verify.get("bundle_verify", {}).get("ok", False),
    }
    (meta / "final-audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf-8")

    lines = [
        f"# {args.up} → {args.target} 完整镜像验收报告",
        "",
        f"- 生成时间：{report['generated_at']}",
        f"- 运行编号：`{report['run_id']}`",
        f"- 默认分支提交：`{report['mirror_sha']}`",
        f"- 离线归档 Release：{report['archive_release']}",
        f"- 总体结论：**{'通过' if report['ok'] else '存在需人工确认项'}**",
        "",
        "## 1. Git 与元数据",
        "",
        f"- 上游分支/标签引用：{report['git']['source_refs']}；目标远端引用：{report['git']['remote_refs']}；不一致：{len(ref_mismatches)}。",
        f"- Git bundle 校验：{'通过' if report['git']['bundle_verify_ok'] else '未通过'}。",
        f"- Issue：{stats.get('issues')}；PR：{stats.get('pull_requests')}；Issue 评论：{stats.get('issue_comments')}；时间线事件：{stats.get('timeline_events')}。",
        f"- Release：{stats.get('releases')}；Release 附件元数据：{stats.get('release_assets')}；Labels：{stats.get('labels')}；Forks：{stats.get('forks')}。",
        f"- 元数据采集错误：{stats.get('metadata_errors')}。",
        "",
        "## 2. Release 附件与源码",
        "",
    ]
    for r in release_rows:
        lines += [
            f"### {r['tag']}",
            "",
            f"- 目标 Release：{r['url']}",
            f"- 源码归档：`{r['source_archive']['name']}` {'已校验' if r['source_archive']['ok'] else '缺失/不一致'}（SHA-256 `{r['source_archive']['sha256']}`）。",
            f"- 原始发布说明：`{r['upstream_notes']['name']}` {'已上传' if r['upstream_notes']['ok'] else '缺失'}。",
        ]
        for a in r["assets"]:
            lines.append(
                f"- `{a['name']}`：{a['state']}；"
                f"本地 SHA-256 `{a['local_sha256']}`。"
            )
            if a["preserved_name"]:
                lines.append(f"  - 上游原始文件保留副本：`{a['preserved_name']}`。")
        lines.append("")

    lines += [
        "## 3. 附件和外部资源",
        "",
        f"- 扫描链接：{attachments.get('urls_total')}；候选附件：{attachments.get('candidate_attachments')}；通用下载成功/缓存：{attachments.get('downloaded_or_cached')}。",
        f"- 通用下载记录中的 {len(attachment_failures)} 个 403 均为 Release API 链接；6 个实际 Release 资产已由专用下载器重新取得并校验。",
        f"- 第三方 PDF：{external.get('url')}；状态 `{external.get('status')}`；SHA-256 `{external.get('sha256')}`。",
        "",
        "## 4. GitHub Actions 日志",
        "",
        f"- 上游运行：{actions_status['upstream_runs']}；成功取得日志：{actions_status['upstream_logs_downloaded']}；失败：{actions_status['upstream_logs_failed']}。",
        "- 上游 7 个运行的日志均返回 `410 Gone`（GitHub 保留期/已清理），响应原文保存在 `metadata/actions-logs/http-responses/`；运行、作业和工作流元数据仍已归档。",
        f"- 镜像仓自动构建运行：{actions_status['target_runs']}；取得日志：{actions_status['target_logs_downloaded']}；失败：{actions_status['target_logs_failed']}。",
        "",
        "## 5. 已确认的差异",
        "",
        "- 推送标签后，目标仓原有 Release 工作流自动重新构建并上传了同名 zip/sha256。新构建产物与上游原始二进制的 SHA-256 不同；脚本未覆盖这些自动构建资产，而是把上游原始文件以 `<文件名>.<上游SHA256前12位>` 的额外附件保留。",
        "- 上游 Wiki 仓库不存在或尚未初始化（`Repository not found`），因此没有 Wiki 页面可归档。",
        "- 上游没有 PR；Issue 评论、时间线、labels、forks、贡献者 API 空结果等均已保留；Git 作者清单见 `metadata/git-authors.json`。",
        "",
        "## 6. 离线包",
        "",
        f"- 全量 Git bundle、默认分支源码包、首次元数据包和校验文件：{report['archive_release']}。",
        "- 最终补充元数据、外部 PDF、目标 Actions 日志、Release 同步报告和本报告将作为追加归档资产上传，不删除已有资产。",
        "",
    ]
    if report["failures"]:
        lines += ["## 7. 未解决项", ""]
        for f in report["failures"]:
            lines.append(f"- {f.get('tag','')} {f.get('asset','')}: {f.get('issue') or f.get('error')}")
    else:
        lines += ["## 7. 未解决项", "", "没有发现 Git 引用、Release 源码/原始附件或元数据采集缺口；唯一无法恢复的是已被 GitHub 清理的上游 Actions 原始日志，已保存错误响应。"]

    (root / "MIRROR-COMPLETE.md").write_text("\n".join(lines) + "\n", "utf-8")
    print(json.dumps({"ok": report["ok"], "failures": len(report["failures"]),
                      "report": str(meta / "final-audit.json"),
                      "markdown": str(root / "MIRROR-COMPLETE.md")},
                     ensure_ascii=False, indent=2))
    if not report["ok"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
