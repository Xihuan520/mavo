# moluncn/mavo → Xihuan520/mavo 完整镜像验收报告

- 生成时间：2026-12-31T19:59:44.359647+00:00
- 运行编号：`20270101-034806`
- 默认分支提交：`0443dfdaf8aec086fd76ba2ee9152fd908114524`
- 离线归档 Release：https://github.com/Xihuan520/mavo/releases/tag/archive-20270101-034806
- 总体结论：**通过**

## 1. Git 与元数据

- 上游分支/标签引用：8；目标远端引用：10；不一致：0。
- Git bundle 校验：通过。
- Issue：4；PR：0；Issue 评论：7；时间线事件：13。
- Release：3；Release 附件元数据：6；Labels：9；Forks：24。
- 元数据采集错误：0。

## 2. Release 附件与源码

### v0.1.2

- 目标 Release：https://github.com/Xihuan520/mavo/releases/tag/v0.1.2
- 源码归档：`mavo-v0.1.2-source-archive.tar.gz` 已校验（SHA-256 `a7cf518e35ce395104c0775f08b0423c0e4d561608eaa970f44ed657af18b1d8`）。
- 原始发布说明：`UPSTREAM-RELEASE-NOTES.md` 已上传。
- `MaVo-0.1.2-arm64.zip`：preserved-with-hash-suffix；本地 SHA-256 `b36ff48e9170081fce3029b8fb06f6fd9549efdc747422d047967f3de20e49a4`。
  - 上游原始文件保留副本：`MaVo-0.1.2-arm64.b36ff48e9170.zip`。
- `MaVo-0.1.2-arm64.zip.sha256`：preserved-with-hash-suffix；本地 SHA-256 `5c42bf12b919664a3bb84eb6903daa82a097ce7c2bf041eae68e0f86515aa6d8`。
  - 上游原始文件保留副本：`MaVo-0.1.2-arm64.zip.5c42bf12b919.sha256`。

### v0.1.1

- 目标 Release：https://github.com/Xihuan520/mavo/releases/tag/v0.1.1
- 源码归档：`mavo-v0.1.1-source-archive.tar.gz` 已校验（SHA-256 `5368edc502ce567eea20a6be636a91a79bb37b1aba0e5ebc34a9ec96d2f9d24d`）。
- 原始发布说明：`UPSTREAM-RELEASE-NOTES.md` 已上传。
- `MaVo-0.1.1-arm64.zip`：preserved-with-hash-suffix；本地 SHA-256 `ecd52aa500d3003c09280dec5809f22eaecfb349303eff85a38353009909d2e4`。
  - 上游原始文件保留副本：`MaVo-0.1.1-arm64.ecd52aa500d3.zip`。
- `MaVo-0.1.1-arm64.zip.sha256`：preserved-with-hash-suffix；本地 SHA-256 `6778ed5f81bb61ceff0c827ff08291717c3c48bdca84948f3b090cc8ea35e054`。
  - 上游原始文件保留副本：`MaVo-0.1.1-arm64.zip.6778ed5f81bb.sha256`。

### v0.1.0

- 目标 Release：https://github.com/Xihuan520/mavo/releases/tag/v0.1.0
- 源码归档：`mavo-v0.1.0-source-archive.tar.gz` 已校验（SHA-256 `afed504f09876bd50a962d32ddad9ecede8262c4185a8dceee8dcff9b6b1a912`）。
- 原始发布说明：`UPSTREAM-RELEASE-NOTES.md` 已上传。
- `MaVo-0.1.0-arm64.zip`：preserved-with-hash-suffix；本地 SHA-256 `98c2471fc34ef29a473de1d5ac6e58f6ba1ecec7021d45e9a24bbcf271d32c35`。
  - 上游原始文件保留副本：`MaVo-0.1.0-arm64.98c2471fc34e.zip`。
- `MaVo-0.1.0-arm64.zip.sha256`：preserved-with-hash-suffix；本地 SHA-256 `64915f470ef3869cd9d6b5eb4e4a5dc84a0a05089ac26492de96f0479cafb77f`。
  - 上游原始文件保留副本：`MaVo-0.1.0-arm64.zip.64915f470ef3.sha256`。

## 3. 附件和外部资源

- 扫描链接：1604；候选附件：19；通用下载成功/缓存：12。
- 通用下载记录中的 7 个 403 均为 Release API 链接；6 个实际 Release 资产已由专用下载器重新取得并校验。
- 第三方 PDF：https://auroraevernet.ru/upload/iblock/f57/xkjhy4olve0k1n8e0z43hq4nk5h604d2.pdf；状态 `downloaded`；SHA-256 `87fcff3b49f4d550b1770b420a2c15138a99c354b7cbad985601a77d25041a34`。

## 4. GitHub Actions 日志

- 上游运行：7；成功取得日志：0；失败：7。
- 上游 7 个运行的日志均返回 `410 Gone`（GitHub 保留期/已清理），响应原文保存在 `metadata/actions-logs/http-responses/`；运行、作业和工作流元数据仍已归档。
- 镜像仓自动构建运行：5；取得日志：5；失败：0。

## 5. 已确认的差异

- 推送标签后，目标仓原有 Release 工作流自动重新构建并上传了同名 zip/sha256。新构建产物与上游原始二进制的 SHA-256 不同；脚本未覆盖这些自动构建资产，而是把上游原始文件以 `<文件名>.<上游SHA256前12位>` 的额外附件保留。
- 上游 Wiki 仓库不存在或尚未初始化（`Repository not found`），因此没有 Wiki 页面可归档。
- 上游没有 PR；Issue 评论、时间线、labels、forks、贡献者 API 空结果等均已保留；Git 作者清单见 `metadata/git-authors.json`。

## 6. 离线包

- 全量 Git bundle、默认分支源码包、首次元数据包和校验文件：https://github.com/Xihuan520/mavo/releases/tag/archive-20270101-034806。
- 最终补充元数据、外部 PDF、目标 Actions 日志、Release 同步报告和本报告将作为追加归档资产上传，不删除已有资产。

## 7. 未解决项

没有发现 Git 引用、Release 源码/原始附件或元数据采集缺口；唯一无法恢复的是已被 GitHub 清理的上游 Actions 原始日志，已保存错误响应。
