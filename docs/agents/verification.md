# Verification

How an agent exercises a change in this repo before it reaches review.
Human setup narrative lives in `README.md`; this file
holds only what an agent needs.

## Starting the environment

```sh
python3 tests/check_no_org_info.py && ruff check . && npm test && python3 tests/test_m2k.py && python3 tests/test_oauth.py && python3 tests/smoke_mcp.py
```

<!-- drift:forge github -->
<!-- drift:entrypoint-cmd python3 tests/check_no_org_info.py && ruff check . && npm test && python3 tests/test_m2k.py && python3 tests/test_oauth.py && python3 tests/smoke_mcp.py -->

It never prompts. A step needing a human aborts non-zero naming the
prerequisite — see Human prerequisites below.

**Proof it ran**: the chain exits zero, and its last stage prints `SMOKE-OK` — `tests/smoke_mcp.py` starts the real
server and asserts real responses from it (tools list, an error reply with the server still alive, 401 without a
token), not just that a process is up. It needs no account, no credential and no network: the upstream is pointed
at a closed local port. One full run takes about 15 seconds.

## Checks

Record what the lookup cannot give. A task runner already names and
describes its own tasks, so copy none of them here; say where they live
and which command lists them.

| What | Command |
| --- | --- |
| The gate: what CI's `test` job runs, minus installing dependencies | the command above |
| The company-information scan alone (the pre-commit hook runs it too) | `python3 tests/check_no_org_info.py` |
| Userscript tests (jsdom) | `npm test` |
| Lint (ruff, only the rules in `ruff.toml`: undefined names, unused imports, syntax errors) | `ruff check .` |
| Python unit tests: the one big file, about 900 checks | `python3 tests/test_m2k.py` |
| OAuth bridge unit tests | `python3 tests/test_oauth.py` |
| Calendar app: type check, rebuild, and `dist/` must match what is committed | `cd apps/calendar && npm ci && npm run check && npm run build && git diff --exit-code -- dist` |
| Server transport and auth flows | `python3 tests/smoke_mcp.py` |

The scan stays first: committed text is public, and a hit costs more the later it is found. CI runs one more
step after these, which expects `python3 src/healthcheck.py` to fail while no server is running.

CI lives in `.github/workflows/ci.yml` and runs on every pull request; `docker.yml` calls the same file before
publishing. Beyond the gate, on a pull request it also checks the calendar app (row above), builds both images for
amd64 without pushing, and checks `src/_version.py` (it warns when files that ship in an image changed but the
version did not, and fails when the new version already exists on Docker Hub or goes backwards).

`tests/test_m2k.py` and `tests/test_oauth.py` import `tests/_offline.py` first: any connection to a non-loopback
host fails the whole run, so a missing stub cannot quietly send fake credentials to the real webmail.

A test that claims to guard a behaviour is not finished until the behaviour has been broken once and the
test went red; then restore it. A green suite only proves nothing broke, not that the test can see the thing.

**A flaky test gets its cause fixed.** A sleep, a retry until green, or a
skip only hides it. Where the cause cannot be found, delete the test and say
why in the request, so the gap is on the record rather than in the suite.

## Human prerequisites

Run once, by a person. The start command fails until they are done.

- [ ] Python 3.12 or newer (CI runs 3.12), in a virtualenv with `python3 -m pip install -r requirements-dev.txt`
      (the image's `requirements.txt` plus ruff); the gate fails at import time without it
- [ ] Node 22 and `npm ci` at the repo root
- [ ] `git config core.hooksPath .githooks`, once per clone, so the scan runs before every commit

No credentials are needed for the gate. Anything that does need them is under Not verified.

## Ports

Nothing to start for the gate: `tests/smoke_mcp.py` launches the MCP server itself, in stdio mode and in
streamable-http mode. One run uses three consecutive ports on `127.0.0.1`: `M2K_SMOKE_PORT` (default `8971`,
kept apart from the deployed `8763`), that plus 1 (OAuth mode) and that plus 2 (Host allowlist probe).

Two gates on the same machine at the same time need different, at least 3 apart, values of `M2K_SMOKE_PORT`
(for example `M2K_SMOKE_PORT=8981 <gate command>`); the default alone collides with the other run.

## Capturing evidence

- Recording: `record-walkthrough` when installed, else Playwright's built-in video. Few changes need one: the UI
  surface is the calendar app (`apps/calendar`, built into `apps/calendar/dist/calendar.html`) and the userscript panel.
- Screenshots: Playwright. A change with no visible effect (the server, the renewal tools) is shown with command
  output instead.
- UI locale: not applicable, the UI has one language (繁體中文; `apps/calendar/calendar.html` declares `zh-Hant`).
  Requests are written in zh-TW too, so nothing needs overriding.

**This document is where the capture rules live**, and the request
document points here rather than restating them. A capture taken on the
developer's own machine carries their account's data, username, and home
paths as readily as a shared environment does. Assert on the frame, a
marker, or fixture data, and crop or mask what the tool happened to be
showing.

For a change behind a mode switch or feature flag, confirm the far end
received the call. A healthy container and a green build are not
evidence that an integration is wired up.

## Not verified

- Live Mail2000 and SSO behaviour — login, CalDAV, the native calendar writes, and the renewal sidecar's real
  Entra sign-in: needs the maintainer's own account and, for the sidecar, a real device. The offline suite uses
  fakes. The maintainer runs the live probes (`tests/live_*`, described in the README's live-test guide).
- A deployed container: images are built and published only by CI after a merge, and the NAS upgrade is the
  maintainer's. There is no local stand-in. **An agent does not deploy, publish, or touch the NAS unless asked.**
- The userscript runs in jsdom here, not inside a real userscript manager in a real browser.

A gap you could have closed is not a gap. Run the check whose dependency
you have already seen running, and report a check you skipped as untried,
rather than recording it here as one this repo cannot run.

<!-- Machine-checkable facts for scripts/check-drift.sh: one marker per file this document relies on. -->
<!-- drift:file tests/smoke_mcp.py -->
<!-- drift:file tests/test_m2k.py -->
<!-- drift:file tests/check_no_org_info.py -->
<!-- drift:file tests/calendar.test.mjs -->
<!-- drift:file requirements.txt -->
<!-- drift:file requirements-dev.txt -->
<!-- drift:file tests/test_oauth.py -->
<!-- drift:file tests/_offline.py -->
<!-- drift:file .githooks/pre-commit -->
