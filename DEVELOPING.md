# Developing AIO with more than one person

Written for two developers (and their Claude sessions) working in the same repo. Read `ENGINEERING_GUIDELINES.md` first; this file covers only how to avoid colliding.

## Why this matters here

- **`main` is production.** SEs run `/update` and the Web UI's Update button, which hard-reset their install to `origin/main`. A broken push breaks every SE's next update.
- **A few files change in almost every commit** and are where merges conflict: `CHANGELOG.md`, `VERSION`, `CLAUDE.md`, `web-ui/app.py` (~3,100 lines), `builder.py`.
- **Sessions share a working tree by default.** Two Claude sessions (or two people) in one folder will `git add` each other's half-finished edits. This has already shipped a broken `main` once.

## The rules

1. **One clone per person, one branch per piece of work.** Never share a working folder. Branch from a fresh `main`: `git switch main && git pull && git switch -c <initials>/<topic>` (e.g. `mt/crma-lenses`).
2. **Never commit to `main` directly and never push to it from a branch's working tree.** Merge through a pull request, so the other person sees it.
3. **Run parallel Claude sessions in separate worktrees**, not the same folder: `git worktree add ../aio-<topic> -b <initials>/<topic> origin/main`. Each worktree needs its own `config.json` (copy it; it's gitignored).
4. **Tell each other what you're touching** before starting anything that edits a shared file (list below). A one-line message is enough: "I'm in `connections.py` and `web-ui/app.py` this week."
5. **Small, short-lived branches.** Merge within a few days. The longer a branch lives, the more `app.py` and `CLAUDE.md` drift under it.
6. **Green tests before every merge:** `python3 -m unittest discover -s tests` must print `OK`. Run it on the branch rebased onto current `origin/main`, not on a stale copy. Don't pipe it through `grep` and chain a push after it (the exit code is lost).
7. **Add a test with every fix or feature**, in the matching `tests/test_*.py`. Without tests the other person can't tell what they broke.
8. **Never commit** `config.json`, `demos/*` (customer data; only `demos/*_package.json` is tracked), `CLAUDE.local.md`, `.claude/settings.local.json`.
9. **Don't touch live orgs outside your own demos.** Only delete assets named in a checkpoint's tracking lists (Guidelines §15). Shared orgs (Tableau Next & Slack, AIO Dev, AIO Dev2) hold other people's work: say in chat before running anything that writes to one (`revintel ... --apply`, `agent-model`, `agentobs`, Agent Analytics `run`).

## Shared files: how to edit them

| File | Rule |
|---|---|
| `CHANGELOG.md` | Add your entry at the top **when you merge**, not when you start. If it conflicts, keep both entries, newest first. |
| `VERSION` | Bump **only at merge time**, on top of whatever `main` has then (minor per feature batch, patch per fix). Never bump on a long-lived branch. Match the version in your changelog heading. |
| `CLAUDE.md` | Add to the one section you need (a bullet in Project structure, a Known Pitfalls entry). Don't reflow or reorder. Pitfalls are append-only. |
| `web-ui/app.py` | Add new routes in a new module/blueprint when you can, rather than in the middle of the file. Keep route edits local. |
| Shared libs (`connections.py`, `builder.py`, `viz_builder.py`, `signal_verifier.py`, `dataapps/assets/cloud/aio.js`, `data_generator.py`) | Every demo depends on them. Announce first, keep the change small, and have the other person review the PR. |

If both of you need the same shared file, whoever started first merges first; the other rebases.

## Daily flow

```
git fetch && git switch main && git pull           # start from current main
git switch -c <initials>/<topic>                   # or: git worktree add ...
# ... work, commit small and often (verified fixes immediately) ...
git fetch && git rebase origin/main                # before opening the PR
python3 -m unittest discover -s tests              # must print OK
git push -u origin <initials>/<topic>
gh pr create                                       # the other person reviews
# after approval, on the branch: bump VERSION, add CHANGELOG entry, merge
```

Before `git add <file>`, run `git diff <file>` and read it. If it holds changes that aren't yours (another session, an edit you forgot), use `git add -p` or leave them out. Never `git add -A` or `git add .`.

If main moved while you worked: `git rebase origin/main`, fix conflicts, re-run the tests. Don't merge `main` into your branch (it makes the history unreadable) and never force-push `main`.

## Testing a change

- Unit tests: `python3 -m unittest discover -s tests` (or one module: `python3 -m unittest tests.test_dataapps`).
- Anything that talks to an org needs a real run. Use **your own demo slug** so checkpoints and org assets don't overlap with the other person's. Slug names embed in Data Cloud streams, workspaces and CRM external IDs.
- Prefer a throwaway org (AIO Dev / Dev2) over the shared Tableau Next & Slack org for experiments.
- State what you verified and what you didn't in the PR and CHANGELOG ("Not verified yet" sections are already the convention).

## Instructions for Claude (paste into the start of a dev session, or reference from `CLAUDE.md`)

> This repo has two human developers, each with their own clone and Claude sessions. Follow `DEVELOPING.md`.
>
> - At the start, run `git status`, `git branch --show-current` and `git fetch`. If you're on `main`, create a branch `<initials>/<topic>` (ask me for the initials and topic if unknown) before editing. Never commit or push to `main`.
> - If the working tree already has changes you didn't make, or a "file changed on disk" notice appears, another session is active: stop, tell me, and don't stage those files.
> - Before every `git add`, `git diff` the file and stage only your own hunks (`git add -p`, or name the files). Never `git add -A`/`.`.
> - Before editing a shared file (`CHANGELOG.md`, `VERSION`, `CLAUDE.md`, `web-ui/app.py`, `builder.py`, `connections.py`, `viz_builder.py`, `signal_verifier.py`, `aio.js`, `data_generator.py`), say so and keep the edit minimal and local. Don't reformat or reorder.
> - Read `ENGINEERING_GUIDELINES.md` and the Known Pitfalls before writing code; reuse existing modules.
> - Add or update a test with every change. Before proposing a merge, rebase on `origin/main` and run `python3 -m unittest discover -s tests`; report the result honestly.
> - Bump `VERSION` and add the `CHANGELOG.md` entry only when I say we're merging, on top of the current `main` values.
> - Never push without asking. Never run commands that write to a shared org, delete org assets, or use `--apply` without my explicit go-ahead in this conversation, and only delete assets listed in the demo's checkpoint.
> - Never commit `config.json`, `demos/`, `CLAUDE.local.md` or `.claude/settings.local.json`.
> - When a session gets long or you're handing off, write the summary into `sessions/` memory (goal, decisions, files touched, open items) so the other developer's session can pick it up.

## Setup for the second developer (once)

1. Clone the repo, run `install.py`, then `/setup` (own `config.json`; never share or commit it).
2. Create your own PAT / Salesforce connections. Don't reuse a teammate's refresh token: Salesforce rejects two processes refreshing the same token at once (`concurrent_request`).
3. Get write access to the GitHub repo. The repo is under an Enterprise Managed User account, so a collaborator must be a Salesforce-EMU account, not a personal one. `main` is protected: direct pushes need a PR with one approval from the other developer (the owner can bypass in an emergency; don't make it a habit). Force-push and deletion of `main` are blocked.
4. Do a first small PR (a docs fix) to practice the flow.

## Open decisions for the two of you

- **Required CI check:** `.github/workflows/tests.yml` runs the unit tests on every PR. Once it has run on `main`, add it as a required status check on the branch protection so a red PR can't merge.
- **Who releases?** Simplest: the PR author merges after approval and does the version bump. Alternative: one person owns releases.
- **Unreleased changelog section:** if `CHANGELOG.md` conflicts keep happening, switch to an "Unreleased" heading that gets its version at merge.
