# m2k 行事曆工具組 Developer Guidelines

這是讓公司 Mail2000（m2k）行事曆好用的工具組：MCP server（`src/`）、使用者腳本（`userscripts/`）、行事曆 App（`apps/calendar/`），以及自動重拿 SSO 閘門通行證的 sidecar（`scripts/`、`docker/renew/`）。

這個 repo 是**公開的**，工具又是對公司 webmail 寫的：進版控、issue、PR 的任何文字，都不能帶真實信箱、部門代碼、組織樹路徑、內部主機，也不能有密碼、Cookie、token、金鑰。`tests/check_no_org_info.py` 擋已知樣式（CI 與 pre-commit 都跑），擋不到的靠自己判斷。

合併到 `main` 就是發版（CI 會發佈 Docker image，發佈後撤不乾淨）：除非使用者說要，不要自己合併、push 到 `main` 或調整 `src/_version.py`。

## Commands
- Gate（CI 跑的那串，約 15 秒、免帳密）：見 `docs/agents/verification.md`
- 每個 clone 做一次：`git config core.hooksPath .githooks`（commit 前先跑上面那個掃描）

## Pointers
- When filing or triaging an issue, read `docs/agents/issue-tracker.md`
- When opening a pull request, read `docs/agents/pull-request.md`
- Before running or reporting verification, read `docs/agents/verification.md`
- 領域用語（行事曆、忙碌時段、與會者…）：`CONTEXT.md`
- 架構決定：`docs/adr/`
- 部署與重拿通行證的 sidecar：`docs/deploy-nas.md`
- 進度與待辦：`PROGRESS.md`

## Prevent Recurrence
- **Candidate**: Name who hits this again, in which file, on what change. No such scenario, nothing to propose.
- **Promote**: Offer the first tier that reaches them and only that one, pending confirmation — enforce it (assert/type/test) with its size quoted, else a comment at that site, else an agent-facing doc (`docs/agents/<topic>.md`, else `docs/agents/lessons-learned.md`) with one backtick-path line under Pointers and one sentence on why the tiers above cannot hold it.
- **Prune**: When adding to a file, audit the rest of it in the same pass. Drop entries once stale (obsolete version, now enforced, duplicated, or a transcript) — not by a fixed count.
