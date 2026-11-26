# Agent instructions

This is the only instructions file. `CLAUDE.md` and `GEMINI.md` are symlinks to it: edit this file, never replace a link with a real file. Keep it short: every agent reads all of it every session, and some truncate long files. A new rule should displace an old one; detail lives in a canonical document linked from here.

## Every session

1. Run `python3 tools/company_memory.py start` (Claude Code runs it automatically). It syncs git without overwriting anyone's work and shows what is current: open work, recent decisions, touched documents and maintenance warnings.
2. If it reports divergence or local changes in the way, stop and report. Never overwrite, discard or merge someone else's work automatically.
3. Before a task, run `python3 tools/company_memory.py context "the task" --target path/of/deliverable` and read what it returns. To look something up, `python3 tools/company_memory.py find "query"`. Do not read the whole repo.

## Where facts live

- One fact, one canonical document. `memory/config.json` lists the authority for each topic; `memory/INDEX.md` (generated) shows the table. Other documents link to it instead of copying it.
- On a contradiction, fix the canonical source and link from the rest.
- Your private memory (if your agent has one) is a cache. If something must survive the session or help another agent, it goes in the canonical document. When they disagree, the repo wins.
- Mark every claim: `DECIDED` (a person decided it, say who and when), `HYPOTHESIS` (unverified: test it before relying on it) or `PENDING`. An agent's inference is never `DECIDED`.
- Open work lives in `PENDING.md`. When an item closes, move it to the Closed table in the same change. Only open an item when the owner asks or it is real work they requested; mention minor risks once instead.
- Decisions live in `DECISIONS.md`, one row each, with date and source.
- Document headers: `**Status:**` (`CURRENT`, `SOURCE`, `HISTORICAL`, `SUPERSEDED`) and `**Reviewed:** YYYY-MM-DD` when you checked it is still true without changing it.

## Corrections

When the owner corrects you, write the correction into its canonical source before the next affected delivery. If the error can be checked by code, add a regression test that fails with it.

## Several agents, one clone

Several agents may work at the same time in this clone. Commit only your own paths, named one by one. Never `git add -A` or `git add .`.

## Secrets and private data

- Keys never enter git. They live in an ignored `.env.<name>` file on each machine. Check that a key exists without printing it.
- The pre-commit hook blocks keys, credential files and the private terms listed in the untracked `.memory-exclusions`. Fix the commit; never use `--no-verify`.
- What may never be written at all is in [`memory/EXCLUSIONS.md`](memory/EXCLUSIONS.md).

## After editing documentation

Run `python3 tools/company_memory.py build` and `python3 tools/company_memory.py check`. Warnings are maintenance that is due, not noise.
