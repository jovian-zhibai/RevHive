# RevHive · 干活规则

## 这是什么

AI 代码审查工具。装在客户机器上，审他们的代码，输出审查报告。

**当前版本**：PyPI 0.3.30（2026-12-14 发布，含运行时断言规则）

## 底线

1. **客户代码不能外传** —— 审查在本地做，不上传任何源码
2. **治理层（`revhive.governance`）的确定性门禁不许绕过** —— 那是产品差异点
3. **测试文件必须有 `test_` 前缀**，否则 pytest 默认不收集（踩过）
4. **发布走 PyPI**，流程见 `python-package-publishing` skill

## 验收标准

| 什么时候 | 跑什么 | 合格线 |
| --- | --- | --- |
| 改任何代码 | `.venv-up/bin/python -m pytest -q` | **365 passed, 1 skipped**（收集 366 项） |
| 改治理层 | 同上 + 检查门禁用例 | 全过 |
| 发版前 | 同上 + build + 上传 | 测试过、PyPI 能查到新版本 |

**测试数变了要同步改本文件。**
跑测试只能用仓库自带的 `.venv-up`（`.venv-up/bin/python -m pytest`）：系统 `python`/`python3` 和 `~/.local/bin/python3.11` 都没装 pytest/ruff，仓库也没有标准 `.venv`。

## 换会话怎么接

1. `CLAUDE.md`（项目结构）
2. `GOVERNANCE.md`（治理层设计）
3. `CHANGELOG.md`
4. 本文件

## 商业状态（重要）

- **装机 1 台 / 付款 0**
- 第一个客户触达**暂缓**（用户 12-05 原话：「还没想好」）
- **SDK webhook 入口待定**：解析到 CF 代理，握手失败需三条路选一条（仅 DNS / ACM $10月 / Tunnel 免费），**只能用户定**

## 已知未完成

| 项 | 状态 |
| --- | --- |
| 客户触达 | 等用户想好 |
| SDK webhook 入口 | 等用户三选一 |
