#!/usr/bin/env python3
"""End-to-end tests: scaffold a brain in a temp dir and exercise every command."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
import company_memory as cm  # noqa: E402

# Fake keys are assembled at runtime so this file never trips the scanner.
FAKE_STRIPE = "sk" + "_live_" + "a1B2c3D4e5F6g7H8i9J0"


def sh(cwd, *args, env=None):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, env=env)


class Brain(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "brain"
        cm.run_init(self.root)
        self.env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
        sh(self.root, "git", "add", "-A", env=self.env)
        sh(self.root, "git", "commit", "-qm", "init", env=self.env)
        self.cwd = os.getcwd()
        os.chdir(self.root)

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def write(self, rel, text):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf8")

    def commit(self, *paths, msg="change"):
        sh(self.root, "git", "add", *paths, env=self.env)
        return sh(self.root, "git", "commit", "-qm", msg, env=self.env)

    def config(self, **changes):
        path = self.root / cm.CONFIG_REL
        data = json.loads(path.read_text())
        data.update(changes)
        path.write_text(json.dumps(data, indent=2))


class InitTests(Brain):
    def test_scaffold_is_clean(self):
        errors, warnings = cm.run_check(self.root)
        self.assertEqual([], errors)
        self.assertTrue((self.root / "CLAUDE.md").is_symlink())
        self.assertEqual("AGENTS.md", os.readlink(self.root / "GEMINI.md"))
        self.assertEqual(".githooks", sh(self.root, "git", "config", "core.hooksPath").stdout.strip())

    def test_init_never_overwrites(self):
        self.write("PENDING.md", "# mine\n")
        report = cm.run_init(self.root)
        self.assertIn("kept   PENDING.md (already exists)", report)
        self.assertEqual("# mine\n", (self.root / "PENDING.md").read_text())


class CheckTests(Brain):
    def test_replaced_symlink_is_an_error(self):
        (self.root / "CLAUDE.md").unlink()
        self.write("CLAUDE.md", "AGENTS.md")
        errors, _ = cm.run_check(self.root)
        self.assertTrue(any("CLAUDE.md is a regular file" in e for e in errors))

    def test_instruction_budget(self):
        self.config(instruction_budget_bytes=500)
        errors, _ = cm.run_check(self.root)
        self.assertTrue(any("agents truncate" in e for e in errors))

    def test_broken_link_and_duplicate_topic(self):
        self.write("notes.md", "# Notes\n\nSee [x](missing.md).\n")
        self.commit("notes.md")
        cfg = json.loads((self.root / cm.CONFIG_REL).read_text())
        cfg["authorities"].append({"topic": "Open work", "path": "notes.md"})
        (self.root / cm.CONFIG_REL).write_text(json.dumps(cfg))
        errors, _ = cm.run_check(self.root)
        self.assertTrue(any("broken link" in e for e in errors))
        self.assertTrue(any("has two authorities" in e for e in errors))

    def test_broken_link_in_instructions_file(self):
        with open(self.root / "AGENTS.md", "a", encoding="utf8") as f:
            f.write("\nSee [rules](docs/missing.md).\n")
        errors, _ = cm.run_check(self.root)
        self.assertTrue(any("AGENTS.md: broken link" in e for e in errors))

    def test_evidence_newer_than_review_warns(self):
        self.write("docs/billing.md", "# Billing\n\n**Reviewed:** 2020-01-01\n")
        self.write("src/billing.py", "x = 1\n")
        self.commit("docs/billing.md", "src/billing.py")
        # Make the doc look old: its own last commit is today, so force the reference via config.
        cfg = json.loads((self.root / cm.CONFIG_REL).read_text())
        cfg["authorities"].append({"topic": "billing", "path": "docs/billing.md", "evidence": ["src/billing.py"]})
        (self.root / cm.CONFIG_REL).write_text(json.dumps(cfg))
        _, warnings = cm.run_check(self.root)
        self.assertFalse(any("evidence changed" in w for w in warnings), "same-day change is not newer")
        dates = {"docs/billing.md": "2020-01-01"}
        warnings = cm.freshness_warnings(self.root, cm.load_config(self.root), date.today(), dates)
        self.assertTrue(any("evidence changed" in w for w in warnings))

    def test_missing_external_repo_is_silent(self):
        cfg = cm.load_config(self.root)
        cfg["authorities"] = [{"topic": "app", "path": "PENDING.md",
                               "evidence": [{"repo": "/nonexistent/repo", "path": "src"}]}]
        self.assertEqual([], cm.freshness_warnings(self.root, cfg, date.today(), {"PENDING.md": "2020-01-01"}))

    def test_closed_row_in_open_table(self):
        text = (self.root / "PENDING.md").read_text().replace("| `PENDING` |", "| `DONE` |", 1)
        self.write("PENDING.md", text)
        _, warnings = cm.run_check(self.root)
        self.assertTrue(any("closed rows" in w for w in warnings))

    def test_stale_index_warns(self):
        self.write("new.md", "# New\n")
        self.commit("new.md")
        _, warnings = cm.run_check(self.root)
        self.assertTrue(any("INDEX.md is out of date" in w for w in warnings))
        cm.run_build(self.root)
        _, warnings = cm.run_check(self.root)
        self.assertFalse(any("INDEX.md" in w for w in warnings))


class FindTests(Brain):
    def test_find_ranks_authority_and_abstains(self):
        self.assertEqual("PENDING.md", cm.rank(self.root, "what is pending next")[0][1])
        self.assertEqual([], cm.rank(self.root, "zebra quantum lasagna"))

    def test_eval_template_cases_pass(self):
        metrics, misses = cm.run_eval(self.root)
        self.assertEqual([], misses)
        self.assertEqual(1.0, metrics["recall_at_3"])
        self.assertEqual(1.0, metrics["abstention"])

    def test_context_route_by_target(self):
        self.write("memory/VOICE.md", "# Voice\n")
        self.commit("memory/VOICE.md")
        self.config(task_routes=[{"id": "writing", "terms": ["post"], "path_prefixes": ["content/"],
                                  "sources": [{"path": "memory/VOICE.md", "role": "voice"}]}])
        out = cm.render_context(self.root, "anything", "content/launch.md")
        self.assertIn("Route `writing`", out)
        self.assertIn("memory/VOICE.md", out)


class StatusTests(Brain):
    def test_status_lists_open_work_and_recent_decisions(self):
        today = date.today().isoformat()
        text = (self.root / "DECISIONS.md").read_text().replace("YYYY-MM-DD", today)
        self.write("DECISIONS.md", text)
        out = cm.render_status(self.root)
        self.assertIn("P-001", out)
        self.assertIn("D-001", out)
        self.assertIn("## Maintenance", out)


class ScanTests(Brain):
    def test_hook_blocks_key_without_printing_it(self):
        self.write("notes.md", f"hello\nSTRIPE={FAKE_STRIPE}\n")
        result = self.commit("notes.md")
        self.assertNotEqual(0, result.returncode)
        self.assertIn("notes.md:2", result.stderr)
        self.assertNotIn(FAKE_STRIPE, result.stderr + result.stdout)

    def test_hook_blocks_env_file_and_private_terms(self):
        self.write(".memory-exclusions", "# private\nJane Placeholder\n")
        self.write("bio.md", "Written by jane placeholder.\n")
        result = self.commit("bio.md")
        self.assertIn("private term", result.stderr)
        self.write(".env.local", "X=1\n")
        sh(self.root, "git", "add", "-f", ".env.local")
        result = sh(self.root, "git", "commit", "-qm", "env", env=self.env)
        self.assertIn("credential file", result.stderr)

    def test_hook_blocks_symlink_replaced_by_file(self):
        (self.root / "CLAUDE.md").unlink()
        self.write("CLAUDE.md", "# my own rules\n")
        result = self.commit("CLAUDE.md")
        self.assertIn("must stay a symlink", result.stderr)

    def test_prose_about_keys_passes(self):
        self.write("notes.md", "The Stripe key lives in .env.stripe; ask for a token: in the dashboard.\n")
        self.assertEqual(0, self.commit("notes.md").returncode)

    def test_scanner_source_does_not_flag_itself(self):
        self.assertEqual([], [f for f in cm.scan(self.root, staged=False)])


class LabelTests(Brain):
    def test_spanish_brain(self):
        self.config(pending_file="PENDIENTES.md", labels={
            "status": "Estado", "reviewed": "Revisado", "closed_heading": "## Cerrados",
            "closed_states": ["HECHO", "DESCARTADO"],
            "statuses": {"VIGENTE": "CURRENT", "FUENTE": "SOURCE", "HISTÓRICO": "HISTORICAL", "SUPERADO": "SUPERSEDED"}})
        self.write("PENDIENTES.md", "# Pendientes\n\n**Estado:** `VIGENTE`\n**Revisado:** 2020-01-01\n\n"
                   "| ID | Estado | Pendiente |\n|---|---|---|\n| P-1 | `HECHO` | listo |\n| P-2 | `PENDIENTE` | falta |\n\n"
                   "## Cerrados\n\n| ID | Estado | Pendiente |\n|---|---|---|\n| P-0 | `HECHO` | viejo |\n")
        self.write("viejo.md", "# Viejo\n\n**Estado:** `HISTÓRICO`\n")
        cfg = cm.load_config(self.root)
        self.assertEqual("HISTORICAL", cm.doc_status((self.root / "viejo.md").read_text(), cfg))
        self.assertEqual(["P-1", "P-2"], [i["id"] for i in cm.open_pending(self.root, cfg)])
        self.assertTrue(any("P-1" in w and "## Cerrados" in w for w in cm.pending_problems(self.root, cfg)))
        self.assertEqual("2020-01-01", cm.reference_date(self.root, "PENDIENTES.md", {}, cfg))
        self.assertIn("| HISTÓRICO |", cm.render_index(self.root, cfg))
        self.assertNotIn("P-1 `HECHO`", cm.render_status(self.root))


if __name__ == "__main__":
    unittest.main()
