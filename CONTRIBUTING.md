# 参与 XUM 开发

本仓库向所有外部社区用户开放 Pull Requests，遵守 [XU GitHub 仓库管理规范](https://github.com/xulang-org/xulang-org/blob/main/.github/REPOSITORY_RULES.md) 与 [XU 代码规范](https://github.com/xulang-org/xu/blob/main/.github/XU_CODING_STANDARDS.md)。

日常开发与修复请先 Fork 本仓库，从 `dev` 建立任务分支并通过 PR 合回 `dev`；正式发布或独立维护变更按规范合入 `main`。

## 修改与验证

请先按 [README.md](README.md) 安装与 `xu.xun` 匹配的 Xu SDK 及原生编译工具链，再在仓库根目录执行检查：

```sh
python3 tools/sync_version.py --check
make native
make check
make build
make test
```

若修改了模块源码、编解码器或对外行为，请按规范更新版本元数据并运行对应的基准/回归验证目标（详见 `Makefile`）。

## 提交 PR

- PR 说明问题与行为变化、受影响的平台/编解码器、版本元数据变化、实际验证命令及结果，以及回滚方式。
- 提交信息采用 `<type>(<scope>): <说明>` 格式，仅暂存明确路径，不提交构建二进制、临时媒体文件、日志或本机配置。
- 使用本人真实的 Git 作者身份，不通过工具或 agent 自动追加 `Co-authored-by:`。
