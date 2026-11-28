---
name: create-verification-skill
description: "Generate a project-local verification skill (.opencode/skills/verify-<app>/) that launches and drives the real app the way a user does and captures proof artifacts — tailored for any language or framework, with built-in Java/Spring Boot recipes. Use when invoked via /create-verification-skill, asked to create a verification or control skill for a repo, or when a project lacks a scripted way to prove runtime API/UI/CLI/service behavior."
license: MIT
compatibility: opencode
metadata:
  source: cursor/plugins/pstack (adapted for OpenCode & Java/Spring Boot)
  category: verification
---

# Create a verification skill

Every serious project needs a scripted way to drive the real app and prove behavior: launch it, exercise a feature the way a user or caller would, and capture verifiable evidence. This skill generates that as a project-local OpenCode skill (`.opencode/skills/verify-<app>/`) tailored to the current repository.

Write the generated skill for the **next agent**, not for a human: it will be read cold, mid-task, by an agent that has never seen this codebase.

> **Java / Spring Boot repositories:** If the repo uses Maven (`pom.xml`), Gradle (`build.gradle` / `build.gradle.kts`), or Spring Boot, read [`references/spring-boot-checklist.md`](references/spring-boot-checklist.md) before starting Step 1 and apply its launch, isolation, doctor, evidence, and cleanup rules.

## 1. Interview the repo, not the user

Answer all five questions by inspecting the codebase first. Only ask the user what cannot be observed from code, config, or docs:

- **Surface:** What does a real user or upstream caller touch? REST/GraphQL/gRPC API, web UI, CLI/TUI, MQ consumer, scheduled job, or library? If multiple surfaces exist, pick the primary one and note the rest.
- **Run:** How does the app start locally? Prefer the repo's documented command (`mvnw`/`gradlew`, `Makefile`, `docker-compose`, `package.json`, `README`). Identify profiles, ports, env vars, database migrations, seed data, and auth prerequisites.
- **Drive:** How can an agent exercise it programmatically? Reuse existing harnesses first (RestAssured, Postman/Newman, Bruno, OpenAPI specs, Playwright/Cypress, curl/httpie scripts, CLI binaries). Only if none exist, design a minimal, repeatable recipe (HTTP via `curl` + `jq` or a small control script, browser/CDP for web, PTY/tmux for CLI).
- **Observe:** What observable evidence proves behavior? HTTP request/response transcripts, read-back queries, DB row checks, Redis/MQ state, application logs, screenshots, or exit codes.
- **Isolate:** Can a verification instance run safely without interfering with a developer's running app or shared dev/test environments (dedicated port, disposable DB/schema/Docker Compose project, isolated data dir)? If full isolation is impossible (e.g., shared Nacos/DB/downstream), document the exact boundary and refuse destructive or double-driven runs.

If the checkout does not build or start as-is, fix or report the exact blocker before generating; a verification skill written against a broken baseline teaches broken steps. When an irrelevant missing asset blocks startup (such as a sample config or empty directory), the generated skill may create it, clearly marked as verification scaffolding, and remove it during cleanup.

## 2. Generate the project-local skill

Write `.opencode/skills/verify-<app>/SKILL.md` with valid OpenCode YAML frontmatter:

```yaml
---
name: verify-<app>
description: "Verify <app> (<surface>) end-to-end against a running instance and capture proof artifacts. Use after code changes, bug fixes, or before opening a PR."
compatibility: opencode
---
```

Ensure every section below is grounded in real commands, routes, ports, and paths from this repo (leave zero placeholders):

- **Launch:** The exact command that builds/starts the app for verification, how its PID and logs are recorded, and how to confirm it is genuinely **ready** (not just a port open — migrations, seed data, and dependency health checks must have completed). Include how to start from an empty/clean state where possible. For short-lived CLIs, launch means building once and running each drive in an isolated temp dir/session.
- **Doctor:** One read-only check that answers "is this instance worth driving?" — process alive, port owned by our run, running build matches current commit/artifact (no stale JAR/build), dependencies healthy, and auth valid. An agent runs Doctor first whenever starting a session or when anything looks off.
- **Drive:** Exact, literal commands/requests/selectors from this repository — never hypothetical examples. Prefer stable handles (versioned API paths, JSON fields, ARIA roles/names, CLI flags with JSON output) over brittle details.
- **Evidence:** Where proof artifacts are written (e.g., `.verify-evidence/<run-id>/`, gitignored) and the proof standards:
  - Exercise the real user/caller path — never internal setters or test-only backdoors.
  - Capture both the action and the resulting state, not only a final status code.
  - Verify side effects (DB rows committed, read-back API response, files written, events/messages emitted, absence of server `ERROR` stack traces).
  - Mocks are allowed only where a production boundary already isolates an external third-party system.
  - When a dry-run or test mode is used, verify what it actually skips by observing (files, DB, network) rather than trusting its flag name.
- **Cleanup:** How to stop instances and remove temporary state created by this run. **Never kill by broad process name** (e.g., never `pkill java` or `taskkill /IM java.exe`); kill only the exact PID(s) and Compose project started by this run. Cleanup removes runtime processes and scratch data, **never the evidence**: proof artifacts must survive teardown at the named path.
- **Helpers:** Any helper script shipped under `.opencode/skills/verify-<app>/scripts/` must be executable (or invoked cleanly across OSes) with its exact invocation, flags, and JSON/exit-code contract documented in `SKILL.md`. A helper the next agent must reverse-engineer is not a helper.

## 3. Seed the feature map

Create `.opencode/skills/verify-<app>/features/README.md` plus one file per core user-facing feature (start with the top 3–5 features discovered from controllers, routes, commands, or docs).

Follow the structure and contract in [`references/feature-map-example/`](references/feature-map-example/):

- `features/README.md`: baseline preconditions, driving conventions, proof & skip reporting rules, feature entry contract, and index links.
- One `<feature>.md` per feature, with a one-paragraph user-POV summary and **exactly four H2 sections** in order:
  1. `## Sub-features`
  2. `## How to get to it (user POV)`
  3. `## Driving it with <harness>` (starts with `Preconditions:`, then labeled bullets pairing action, exact command, and observable result)
  4. `## Gotchas`

Keep internal implementation details (class names, private methods) out of the feature map. If seed data or local environment lacks a precondition a journey requires, the journey must report a failure and record the unmet precondition in `Gotchas` — never weaken the journey to make it pass.

## 4. Prove the generated skill before handing it over

Execute the generated skill's own instructions end-to-end once:

1. Run **Launch** and wait for readiness.
2. Run **Doctor** and confirm it passes.
3. Drive **one** mapped feature end-to-end (one is enough; the feature map covers the rest for future runs).
4. Capture **Evidence** at the named artifact directory.
5. Run **Cleanup**.
6. Confirm the proof artifacts still exist after cleanup and no verification process/container was left stranded.

If any step fails, fix the generated skill (running Cleanup after every failed attempt so ports and processes do not leak) and re-verify. A generated skill that has never been executed end-to-end is a draft, not a deliverable.

If you had to prove the skill in a stand-in environment (e.g., H2/Testcontainers or mocked downstream instead of the full staging stack), explicitly list every setup difference that remains unverified on the real target.

## 5. Offer the maintenance loop

After delivering the verified skill, remind the user to commit `.opencode/skills/verify-<app>/` (and ignore `.verify-evidence/` in `.gitignore`), and point them to `maintain-verification-skill` (`/maintain-verification-skill`) to keep the verification skill and feature map aligned as the codebase evolves.
