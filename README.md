# company-memory

**The chat is disposable. The repo is the memory.**

Coding agents degrade as a conversation fills up: old results, discarded ideas and contradicting instructions pile up until the agent can't tell what is current. Compaction summarizes and loses detail. Switching agents (Claude Code, Codex, Gemini/Antigravity) or machines starts from zero.

company-memory doesn't try to make the context window infinite. It makes the conversation unimportant: every fact, decision and open item lives in one canonical document in a git repo, every session starts from the same synced state, and agents read only what the task needs.

It is one Python file (standard library only), a short protocol in `AGENTS.md`, and a pre-commit hook.

## What it is not

Storing agent memory as Markdown in git is a solved idea; dozens of tools do it. company-memory is about **governing** that memory when several agents and several machines write to it:

| Problem | What company-memory does |
|---|---|
| Two documents say different things | One topic, one canonical document, declared in `memory/config.json`; `check` rejects a topic with two authorities |
| The agent trusts what it remembers | Every session runs `company-memory start`: safe `git pull --ff-only`, then open work, recent decisions, touched docs and maintenance warnings |
| An agent overwrites another agent's work | Sync never merges or discards; agents commit only their own paths |
| "Decided" things nobody decided | Claims are `DECIDED` (by a named person), `HYPOTHESIS` or `PENDING`; an agent's inference is never `DECIDED` |
| Docs rot silently | An authority can declare its evidence (files, even in another repo); `check` warns when the evidence changed after the doc was last reviewed |
| Instruction files drift between agents | One `AGENTS.md`; `CLAUDE.md` and `GEMINI.md` are symlinks, and the hook refuses to commit them as real files |
| Rules get truncated | `check` enforces a byte budget on `AGENTS.md` (Antigravity truncates rule files at 24 000 bytes) |
| A key or a private name gets committed | Pre-commit scan of what enters the commit only: provider keys, credential files, and private terms listed in an untracked file |
| "Do we need embeddings?" | `company-memory eval` measures recall@3, MRR and abstention on your own cases before you add infrastructure |
| The same correction, again | Corrections go into the canonical source, with a regression test when the error is checkable by code |

## Quickstart

```bash
git clone https://github.com/AnthonySmith96/company-memory.git
python3 company-memory/company_memory.py init ~/my-project-brain   # or an existing repo: init never overwrites
cd ~/my-project-brain
python3 tools/company_memory.py check
```

`init` adds `AGENTS.md` (+ `CLAUDE.md`/`GEMINI.md` symlinks), `PENDING.md`, `DECISIONS.md`, `memory/config.json`, `memory/EXCLUSIONS.md`, retrieval cases, the pre-commit hook, a Claude Code SessionStart hook and skill, and a vendored `tools/company_memory.py`, so every agent and every machine gets the same tool through git.

Then register your existing documents as authorities in `memory/config.json`:

```json
{"topic": "billing rules", "path": "docs/billing.md",
 "keywords": ["invoice", "tax", "refund"],
 "evidence": ["src/billing/", {"repo": "~/code/api", "path": "billing/"}]}
```

Evidence in a repo that isn't on the current machine is skipped silently.

Brains don't have to be in English. `labels` sets the words your documents use:

```json
"labels": {"status": "Estado", "reviewed": "Revisado", "closed_heading": "## Cerrados",
           "closed_states": ["HECHO", "DESCARTADO"],
           "statuses": {"VIGENTE": "CURRENT", "FUENTE": "SOURCE", "HISTÓRICO": "HISTORICAL", "SUPERADO": "SUPERSEDED"}}
```

## Commands

| Command | Use |
|---|---|
| `start` | Session start: safe sync, enable the hook on this machine, print `status` |
| `status` | Open work, decisions of the last 14 days, docs touched in 7 days, maintenance warnings (capped at 9 000 chars, under Claude Code's hook output limit) |
| `context "task" --target path` | What to read before a task: the route's sources in order, then related docs |
| `find "query"` | Deterministic lexical ranking with authority keywords and aliases; returns nothing rather than a guess |
| `build` | Regenerate `memory/INDEX.md` |
| `check` | Errors: missing authorities, duplicate topics, broken links, replaced symlinks, instruction budget. Warnings: stale or out-of-evidence authorities, closed items in the open table, stale index |
| `scan --staged` / `--all` | The pre-commit scan; never prints the value it found |
| `eval` | Retrieval quality on `memory/retrieval_cases.json`; exits non-zero below the floor in config |

## Agents

- **Claude Code** runs `company-memory start` automatically through the SessionStart hook in `.claude/settings.json` (it also fires after compaction, which is when you want it), and gets the `company-memory` skill.
- **Codex** and **Gemini CLI / Antigravity** read `AGENTS.md` (or `GEMINI.md`), which tells them to run `company-memory start`. Antigravity does not load instruction files from subfolders, so keep one at the root.
- The pre-commit hook is plain git, so it protects commits from any agent or human.

## Design choices

- **No embeddings, no server, no MCP.** Lexical search plus explicit authorities and task routes. If `eval` shows that isn't enough for your repo, you'll know with a number.
- **High-certainty secret patterns only.** A false positive stops an agent working unattended at 11 pm. Prose about keys passes; a line can be allowed with `memory:allow`.
- **The hook checks only the staged diff.** Another session's half-done work never blocks your commit.
- **Warnings must be rare to be read.** Freshness is driven by evidence when declared, not just by age.
- **Nothing is deleted automatically.** company-memory reports; people decide.

## Limits

Agents still degrade in long sessions; company-memory shortens what they need to remember, it doesn't remove the limit. The protocol works only if agents follow `AGENTS.md`; the hook and `check` catch the mechanical failures, not judgment. Tested on Linux (Python 3.14). macOS and Python 3.10+ are expected to work but not yet verified.

## License

MIT. Built at [Cyberindustree](https://cyberindustree.org) from a second brain that coding agents work in every day, across several machines.
