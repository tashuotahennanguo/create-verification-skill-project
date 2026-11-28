---
name: maintain-verification-skill
description: "Audit and update a project-local verification skill (.opencode/skills/verify-<app>/) and its feature map so they stay accurate as the codebase changes: parallel source audit per feature, one live verification pass covering every feature, and concise report or PR of proven fixes. Use for /maintain-verification-skill or when asked to audit/sync the verify skill."
license: MIT
compatibility: opencode
metadata:
  source: cursor/plugins/pstack (adapted for OpenCode & Java/Spring Boot)
  category: verification
---

# Maintain a verification skill

A feature map drifts the moment application code changes. This skill is the upkeep loop for a project-local verification skill created by `create-verification-skill`. The unit of rigor is the **feature**: check every feature file against current source code and exercise every feature live.

## Outcomes

End every run with exactly one outcome and state it clearly:

- **clean** — every feature received source and live coverage; no corrections needed. Make no branch or PR.
- **changed** — proven documentation, harness, or feature-map corrections were applied (and re-verified live), ready for a single focused commit/PR.
- **blocked** — coverage could not complete or a fix could not be verified safely. Name the exact blocker.

## Edit scope

Only edit files inside the verification skill's own directory (`.opencode/skills/verify-<app>/SKILL.md`, `features/`, and `scripts/`). **Never edit product code during a maintenance run:** if a mapped behavior no longer works in the app, it is either doc drift (update the map) or a product regression (report it clearly — never hide a regression by weakening the map).

## Maintenance Pass

0. **Locate the target.** Find the project-local verification skill whose body has Launch/Drive sections and a `features/` map (usually `.opencode/skills/verify-*/`, or `.agents/skills/verify-*/`). If multiple exist, ask which one to maintain. If none exists, stop and point the user to `/create-verification-skill`.

1. **Index hygiene.** Read `features/README.md` and list sibling `.md` files in `features/`. Fix missing, extra, duplicate, or dead links. Keep it lightweight.

2. **Source wave.** Inspect every feature file against current source code. Where OpenCode supports read-only subagents (e.g., `explore`), launch one read-only subagent per feature file concurrently; otherwise inspect each feature systematically without editing files. For each feature, determine:
   - What the user/caller-facing behavior currently is (with file/line citations).
   - Likely doc or harness drift (e.g., changed route path, renamed JSON field, new auth header, changed status code), or `none`.
   - One concise live-verification recipe.

3. **Reconcile.** Merge overlapping recipes into as few clean app states as practical. Spot-check cited drift. Sweep recent git commits (e.g., new controllers, endpoints, CLI commands, or pages since the skill was last updated) for user-facing features missing from the map — require a concrete source path before flagging a feature as missing.

4. **Live pass (required even when source looks clean).** Drive the app serially from the coordinator following the verification skill's own Launch model (e.g., one long-lived Spring Boot JVM + disposable stack for services/UIs, or isolated per-drive sessions for CLIs). Exercise every mapped feature at least once while holding three invariants:
   - **Health invariant:** Run `Doctor` before the first drive, before each fresh session, and immediately after any failed drive. If state is wedged despite a healthy process, reset state or relaunch rather than guessing.
   - **Evidence invariant:** Captured proof artifacts survive every cleanup; verify they exist on disk at the named location after teardown.
   - **Cleanliness invariant:** Nothing started by a drive outlives the run — clean up failed-iteration residue too (exact PID / unique Compose project only; never kill unrelated developer processes).

   If a `Doctor` failure is caused by skill drift (e.g., renamed Actuator path or changed startup flag), fix the skill under edit scope, restart only what the fix invalidated, and retry once before calling the run `blocked`. A feature that cannot be reached is marked `verified-unreachable` only with the concrete unmet precondition (auth, external sandbox, OS, license) and attempted command; if the map omitted that precondition, record that as drift. Re-drive any harness fix live before finishing. Run final teardown only after the last drive (including re-proofs) completes.

5. **Triage.**
   - Wrong or missing user-POV behavior, route, or precondition -> **doc drift** (fix in `features/` or `SKILL.md`).
   - Working app behavior the harness/script fails to drive -> **harness gap** (fix script, document invocation, re-run live).
   - Real application bug or broken behavior -> **product regression** (record with reproduction evidence for the user; do not modify product code and do not weaken the feature map).

6. **Deliver or stop.** For `changed`: re-read every modified file in `.opencode/skills/verify-<app>/`, summarize confirmed drift, coverage, and any product regressions found. For `clean` or `blocked`: leave the working tree clean and report coverage and blockers honestly.

Keep concise run notes (features covered, unreachable prerequisites, confirmed drift, outcome) in a scratch/gitignored location; do not commit run logs.
