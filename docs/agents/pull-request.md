# Pull requests

Write PR titles, descriptions, and comments in **繁體中文（zh-TW）**.
**Git commit messages are 繁體中文, not English**: that is how this repo's history is written. A Conventional
Commit prefix (`feat:`, `fix:`, …), then a short subject saying what the commit does; the reason goes in the PR
description, not the commit body, and no reviewer, AI tool or phase number appears in a message. They live in
history and get searched by tooling.

This repo has no native PR template and no tracked-issue requirement, so this file is the structure.

## Preparing

- Work on a feature branch. Never prepare a request from the default branch.
- Prefix the title with a Conventional Commit type (`feat:`, `fix:`, …) and write it in 繁體中文: the squash merge
  uses the title as the commit subject, and a version bump goes in parentheses at the end of the title
  (for example `(1.28.0)`) when `src/_version.py` changes.
- Most requests have no tracked issue: leave out any Related Issue section. When one does implement an issue,
  link it with `Closes #<n>`; never leave an unlinked `Closes #` or empty issue marker.
- **Do not open a request, draft included, without the developer asking.**
- Open a request with `gh pr create` and update it with `gh pr edit`.

## Description shape

1. A plain-language opening: what changed and why, as a reviewer who did
   not write it would need it.
2. A visual the forge renders inline, chosen by what changed:

   | Change | Visual |
   | --- | --- |
   | Flow or state transition | Mermaid `flowchart` / `stateDiagram` |
   | Cross-service or API interaction | Mermaid `sequenceDiagram` |
   | Data model | Mermaid `erDiagram` |
   | Appearance | Before/after screenshots |
   | Multi-step interaction | Short recording |
   | Backend or library only | None; test output instead |

   Pair before and after. At most one diagram unless it is such a pair.

   In a Mermaid label, write a path parameter as `:id`, not `{id}` — `{}`
   opens a rhombus node and fails the parse — and break lines with `<br/>`,
   not `\n`, which is not a line break inside a quoted label.

   Upload the file with the repeatable `--attach` flag —
   `gh pr create --attach './after.png#After'`.
   Alt text follows the path after `#`, and a path the body already
   references as `![alt](./after.png)` is rewritten to point at the
   uploaded asset. Only when capture is genuinely impossible, leave a
   named placeholder comment.
3. A collapsed technical trailer holding implementation notes, verification,
   and lessons learned. Skip affected paths — the forge's own diff view
   already shows those.

**No personally identifiable information in any attachment**, whatever
you end up attaching. `verification.md`'s capture rules say what that
means here.

## Risk tier

Every request states its tier in one line, set by what the change
touches, not by who wrote it, such as `Risk: Medium — changes how
retries back off`.

| Tier | The change touches |
| --- | --- |
| Low | Documentation, copy, tests only, or an addition behind a flag that ships off |
| Medium | Any other behaviour, including an always-human path below; add Merge confidence when a plain `git revert` would not undo it |


**Always-human paths**: `.github/workflows/` (CI and image publishing), `Dockerfile` and `docker/`, `src/_version.py`
(a version bump that reaches `main` publishes Docker images), `src/m2k_oauth.py` (auth), and the credential-handling
code in `scripts/` (`secret_seal.py`, `auto_renew_gate_cookie.py`, `register_gate_passkey.py`, `renew_gate_cookie.py`).
A change touching one is never Low, and the maintainer reads that diff before anything merges.

**Enforced by the forge**: nothing yet. There is no `CODEOWNERS`, no branch protection on `main` (the branch
protection API answers "Branch not protected") and no repository ruleset. The tier names the risk; with one
maintainer, the merge itself is their decision.

An agent's or bot's approval never counts as a person's. On a request an
agent wrote, the person who directed the agent is its accountable author.

## Merge confidence

Add this section only when a plain `git revert` would not undo the change or
an external consumer is affected; otherwise omit it. A known risk is
mergeable when evidence and a mitigation cover it:

- **Risk**: what could go wrong and who notices — which users, consumers, or
  downstream systems — and how soon.
- **Evidence**: the tests, CI jobs, smoke output, or staging check that
  exercise the risky path. Confirm a CI job actually ran on this change; a
  job skipped by a path filter is no evidence.
- **Mitigation**: what limits the damage — a backup and restore path, a
  feature flag, a staged rollout, or written confirmation from whoever runs
  an external dependency.

With neither evidence nor mitigation, say so and keep the request a draft.

## Tests land with the behaviour

- **Product logic**: `src/`, `userscripts/`, `apps/calendar/src/`, and `scripts/` (the gate-cookie renewal tools are
  product code, tested in `tests/test_m2k.py`). A change here lands with its tests in the same request: Python in
  `tests/test_m2k.py`, the userscript in `tests/calendar.test.mjs`, server transport and auth flows in
  `tests/smoke_mcp.py`.
- **Exempt**: `docs/`, Markdown, `.github/`, `.githooks/`, `Dockerfile` and `docker/` (CI builds the images),
  `tests/live_*` probes, and dependency bumps with no behaviour change.
- **Structurally untestable** code — configuration classes, all-static
  factories — is declared in the description, naming what covers it instead.

No coverage threshold. The reviewer judges whether the new behaviour is
actually exercised.

## Review readiness

Nothing unverified enters review. Two orders satisfy that:

- **Default**: verify locally per `verification.md`, then open the
  request with the evidence.
- **When only the real Mail2000 / SSO can verify** (live behaviour the offline fakes cannot reproduce — see Not
  verified in `verification.md`): the maintainer runs the live probes. Say in the description what still needs one;
  open the request as a draft (`gh pr create --draft`) when the change should not merge before that run.

State in the description which paths were verified and which were not,
with the reason.

## Merging publishes images

Merging to `main` is a release. CI (`.github/workflows/docker.yml`) runs the gate, and when the version in
`src/_version.py` is not yet a tag on Docker Hub it publishes `a26007565/m2k-calendar` and
`a26007565/m2k-gate-renew` (`:<version>` and `:latest`, amd64 and arm64). A published tag cannot be cleanly taken
back, and a deployed NAS picks `:latest` up on its own schedule.

- Merge with `gh pr merge --squash`, and only when the developer says to.
- Before bumping `src/_version.py`, list the tags that already exist on Docker Hub for both images; a version that
  is already taken is skipped by CI, and `:latest` must never move backwards.
- The squash commit subject is the PR title, so the title rules above apply to history too.
