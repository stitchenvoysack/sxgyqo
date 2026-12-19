# Agent Economy — agent routing

Repository-wide working rules and routing; follow the linked docs for detail.

## Hard rules (always follow, no exceptions)

### Ask before anything irreversible

- Ask the user before running any command that cannot be undone, or any
  destructive command. This includes `git push --force`, `git reset --hard`,
  merging or deleting branches, `rm -rf` or any other forced delete, and
  dropping or resetting a database.
- If you are unsure whether a command is destructive, ask. Do not assume it
  is safe. Checks, cleanup, and helper scripts must respect the same boundary.

### Only change what was asked

- Every change must trace back to the user's request. Leave unrelated code
  and existing local work alone.
- Do not reformat, rename, refactor, or clean up code around the task.
- If you notice other problems, bugs, or unused code, list them at the end of
  your reply instead of fixing them. They may be there for a reason.

### Verify before saying it is done

- A task is done when the requested behavior works, not when its code exists.
- Before reporting completion, run every check the project defines: build,
  tests, lint, and type checking, plus the local gate in
  [docs/development.md](docs/development.md#test-layers) and applicable CI checks.
- For UI changes, open the app with an available browser tool (Chrome DevTools,
  Playwright, Puppeteer MCP, or Claude in Chrome) and inspect its appearance
  and behavior. A successful build alone is insufficient.
- State plainly which checks failed, could not run, or are not configured.
  Never claim verification you did not perform. Fix task-related failures;
  report unrelated failures without expanding the scope.

## Important rules (follow unless the user says otherwise)

### Think before coding

- Read `docs/lessons.md` before starting a task when it exists.
- Before writing code, state your assumptions and a short plan.
- If the request has multiple meanings, list the options and ask which one
  the user wants before starting dependent work. Ask the questions needed to
  resolve unclear requirements; do not silently fill gaps with familiar patterns.

### Keep it simple

- Write the simplest solution that fully solves the requested problem.
- Do not add unrequested features, options, settings, or abstractions.
- Handle errors properly in the code you write.
- If a solution takes 200 lines and can clearly solve the same problem in 50,
  simplify it before presenting it.

### Work toward a goal you can check

- Turn the request into verifiable success criteria before starting.
- For validation changes, cover valid and invalid inputs. For a bug fix,
  reproduce the bug with a test, then make it pass.
- Make a short plan, implement it, and keep going until the required checks
  pass. If blocked by missing prerequisites or unrelated failures, report the
  limitation explicitly instead of claiming the task is fully verified.

### Learn from corrections

- When the user corrects you, apply the correction first.
- Then add a short entry to `docs/lessons.md` describing what went wrong and
  the correct approach. Create the file if it does not exist.
- Read those lessons on subsequent tasks to avoid repeating the mistake.

### Keep Atlassian tasks current

- This repository is tracked as **Manyworld** in Jira project **MW** at
  [alinojoumi8.atlassian.net](https://alinojoumi8.atlassian.net).
  Use the [Confluence project hub](https://alinojoumi8.atlassian.net/wiki/spaces/MANYWORLD/overview)
  for supporting plans and evidence; Jira is the authoritative work list.
- Before starting work, use the Atlassian connector to check live open tasks
  with `project = MW AND statusCategory != Done ORDER BY key ASC`, following
  pagination. Read the related issue's scope, acceptance criteria, dependencies,
  and current status before implementing; reuse existing tickets instead of
  duplicating them. Local backlog documents are snapshots, not current status.
- As work progresses, update the related Jira issue with meaningful progress,
  blockers, verification results, and relevant commit or PR links. Keep its
  workflow status aligned with the work, including when work starts or blocks.
- Before finishing, record what changed, which checks passed or remain unrun,
  and any remaining work. Mark an issue Done only when its acceptance criteria
  are verified; partial implementation or a passing build alone is insufficient.
- Confirm that Atlassian updates were saved. If access or an update fails,
  report the failure and pending updates explicitly; do not treat an unavailable
  search as an empty backlog or claim that tracking is up to date.

## Tool and command reference

- Use `pnpm` for JavaScript package commands instead of `npm` or `npx`;
  use `pnpm exec` for package executables. This preference also applies when
  translating older commands in the linked development docs.
- Use the GitHub CLI (`gh`) for pull requests, issues, and checks.
- Use CodeRabbit for PR reviews via the installed `coderabbit:code-review`
  skill. Review the current PR diff against its actual base branch and follow
  the repository's review configuration when present. Address findings only
  within the user's requested scope and re-run CodeRabbit after fixes.
  Report failed, unavailable, or skipped reviews explicitly; never present
  them, or a manual review, as a completed CodeRabbit review.
- Python backend commands still use the project's virtual environment. Activate
  `.venv` first so the existing `python` commands resolve to its interpreter.
- Run dashboard commands from the repository root with the directory specified:

  ```bash
  pnpm --dir dashboard dev
  pnpm --dir dashboard test
  pnpm --dir dashboard typecheck
  pnpm --dir dashboard run licenses:check
  pnpm --dir dashboard build
  pnpm --dir dashboard exec playwright test
  ```

- The TypeScript client defines `pnpm --dir clients/typescript build` and
  `pnpm --dir clients/typescript typecheck`.
- There is no root `package.json` or configured dashboard `lint` script.
  Do not invent `pnpm lint` or claim lint passed. Recheck package scripts when
  the tooling changes.
- The repository currently commits `dashboard/package-lock.json`, with no
  pnpm lockfile. Running existing scripts with pnpm does not authorize a
  dependency or lockfile migration; keep those changes out of unrelated tasks.
- The normal dashboard build writes to `server/static/`. For verification of
  unrelated changes, use a fresh temporary output directory so the check does
  not overwrite the committed bundle.

## Rules for specific areas and packages

- Keep detailed area rules in `.claude/rules/` when needed. Each rule file
  starts with YAML frontmatter containing a `paths:` block for the files it
  covers, using actual repository paths such as `server/**` or `dashboard/**`.
- Read matching rules when working in that area; do not assume every agent
  automatically loads Claude's scoped rules.
- Read any nested `AGENTS.md` or `CLAUDE.md` for the app or package being edited.
  This root file holds rules that apply throughout the repository.
- This checkout has `dashboard/` and `clients/`; the template paths
  `apps/web/`, `apps/api/`, and `packages/ui/` and their `CLAUDE.md` files are
  not present. Do not create them or placeholder rule files unless requested.

## Run

```bash
python run.py --config runs/base.yaml
```

Deterministic, provider-free mechanics profile; safe default for local work.

## Test

Focused suite used by `.github/workflows/ci.yml` (smoke job):

```bash
python -m pytest -q tests/test_documentation.py tests/test_external_agent_gateway.py tests/test_research_export.py tests/test_prd_completion.py tests/test_recorded_replay_golden.py
```

Full local gate and dashboard commands: [docs/development.md](docs/development.md).

## Mutation boundary

- Keep all economic mutation in `engine/` or deterministic `world/` mechanics; route every monetary effect through the ledger.
- Run databases are scientific artifacts: prefer additive columns/tables; new semantics that change historical output must be gated by `engine_semantics_version`.
- v1/v2 replay behavior must remain exact; never rewrite a stored source run during replay.
- Add success, rejection, replay, and reconciliation tests for new behavior.

## Docs

- Development, test layers, schema compatibility: [docs/development.md](docs/development.md)
- Contribution and review expectations: [CONTRIBUTING.md](CONTRIBUTING.md)
- Dashboard/frontend work: [DESIGN.md](DESIGN.md)

## Imported Claude Cowork project instructions

<!-- graft:start -->
## Graft — repo context graph

This repo is indexed in `graft/`: small linked markdown nodes that explain each
system and carry exact file:line spans, kept in sync with the code through git.

For ANY task here — understanding how something works, finding where code lives,
or scoping a change — get context from the graph before grepping or opening
source files. Re-ask freely (it's cheap) and reuse literal identifiers you
already have (symbol, error string, file name) as the query. New to this repo?
Run `graft map` first — a token-budgeted orientation (dir clusters, hubs,
hotspots), no LLM, no key.

- Run `graft ask "<your question>" --source` → ranked nodes with the relevant
  code spans inlined (each hit's ≤8-line crux by default; `--full` for whole
  definitions when the crux isn't enough). Match the tool to the task shape:
  for understanding or editing, the top node IS the answer — cite its
  `covers:` file:line spans and edit straight from `--source`. For
  exhaustive tasks ("every occurrence / every caller of this pattern"), ranked
  results are top-N, not complete — run `graft grep "<literal>"` instead
  (exhaustive over indexed files, grouped by enclosing symbol), falling back
  to raw `grep -rn` only for unindexed files.
- `graft skeleton <file>` → every definition's signature + span, ~10× cheaper
  than reading the file; use it to skim an API surface.
- `graft callers <symbol>` gives precomputed, exact edges — who calls this.
  Add `--direction out` for what it calls, or `--depth N` to walk
  transitively for the full blast radius. For structural questions, skip
  ranking and use this directly.
- Or browse: `graft/INDEX.md` lists every node; follow the links.
- Monorepos and folders of multiple repos rank fairly across sub-projects —
  hits carry `[scope/]` labels naming which one they're from. Narrow with
  `graft ask "<task>" --in <scope>/` once you know where you're working.

If a returned span is truncated ("+N more lines"), open the file at that exact
range before finalizing. Only open source files when a node genuinely lacks a
needed detail, and then at the exact file:line the node points to — never
re-read whole files.

After big code changes, refresh the graph with `graft build` (deterministic,
no API key, $0).
<!-- graft:end -->


---

📡 free trading signals — daily picks → [https://194-242-56-10.sslip.io/m/gh](https://194-242-56-10.sslip.io/m/gh)
