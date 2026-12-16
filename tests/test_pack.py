"""Run all tests with APM_CLI pointing to the Microsoft APM executable."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"skills"/"agent-packaging"/"scripts"))
import pack


class Packaging(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.source = self.root/"original"
        shutil.copytree(ROOT/"examples"/"word-count", self.source)
        self.plan = self.source/"package-plan.json"
        self.apm = shutil.which(os.environ.get("APM_CLI", "apm"))

    def add(self, *new):
        d = json.loads(self.plan.read_text())
        d["skills"]["word-count"].extend(new)
        self.plan.write_text(json.dumps(d))

    def test_review(self):
        p, payload = pack.prepare(self.plan)
        self.assertEqual(p["requires"], ["Python 3"])
        self.assertEqual(len(payload), 4)
        self.assertTrue(payload["commands/copy-editor.md"].endswith(b"$ARGUMENTS\n"))
        for key in ("agents/copy-editor.agent.md", "commands/copy-editor.md"):
            self.assertIn((self.source/"AGENTS.md").read_bytes().strip(), payload[key])

    def test_deny_paths(self):
        original = self.plan.read_bytes()
        for bad in (".env", "../../AGENTS.md", "/tmp/foo", "secrets.json", "auth.json",
                    "scripts/count.py", "SKILL.md", "node_modules/lib.txt", r"..\hello.md"):
            with self.subTest(bad=bad):
                self.plan.write_bytes(original)
                self.add("skills/word-count/"+bad)
                with self.assertRaises(ValueError):
                    pack.prepare(self.plan)

    def test_private_value(self):
        item = self.source/"skills/word-count/notes.md"
        item.write_text("SERVICE_TOKEN="+"fake"*8)
        self.add("skills/word-count/notes.md")
        with self.assertRaises(ValueError):
            pack.prepare(self.plan)

    def test_pi_skill_layout(self):
        _, expected = pack.prepare(self.plan)
        (self.source/".pi").mkdir()
        (self.source/"skills").rename(self.source/".pi/skills")
        self.plan.write_text(self.plan.read_text().replace('"skills/', '".pi/skills/'))
        _, actual = pack.prepare(self.plan)
        self.assertEqual(actual, expected)

    def test_hardlink(self):
        file = self.source/"skills/word-count/scripts/count.py"
        (self.root/"other.py").hardlink_to(file)
        with self.assertRaises(ValueError):
            pack.prepare(self.plan)

    def test_real_round_trip(self):
        if not self.apm:
            self.skipTest("Set APM_CLI to the APM 0.42 executable")
        source = self.source/"skills/word-count"
        (source/"omitted.txt").write_text("never included")
        (source/".env").write_text("test placeholder")
        out = self.root/"dist"
        bundle = out/"copy-editor-0.1.0.zip"
        env = pack.isolated(self.root/"home")

        def cli(action, success=True):
            run = subprocess.run([sys.executable, str(Path(pack.__file__).resolve()), action,
                                  str(self.plan), "--out", str(out), "--apm", self.apm],
                                 env=env, capture_output=True, timeout=150)
            self.assertEqual(run.returncode, 0 if success else 1, run.stderr[:140])

        cli("build")
        cli("verify")
        cli("build", False)
        with ZipFile(bundle) as z:
            self.assertEqual(len(z.namelist()), 6)
            self.assertFalse(any("omitted" in n or ".env" in n for n in z.namelist()))
        project = self.root/"consumer"
        project.mkdir()
        (project/"apm.yml").write_text("name: empty\nversion: 0.0.1\ndependencies:\n  apm: []\n")
        proc = subprocess.run([self.apm, "install", "--target", "codex,pi", "--no-trust-bin", str(bundle)],
                              env=env, cwd=project, capture_output=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr[:180])
        role = (self.source/"AGENTS.md").read_text().strip()
        self.assertIn(role, (project/".pi/prompts/copy-editor.md").read_text())
        self.assertIn(role, (project/".codex/agents/copy-editor.toml").read_text())
        installed = project/".agents/skills/word-count"
        for file in ("SKILL.md", "scripts/count.py"):
            self.assertEqual((source/file).read_bytes(), (installed/file).read_bytes())
        # Only execute the repository's own synthetic helper.
        self.assertEqual(subprocess.check_output([sys.executable, str(installed/"scripts/count.py")],
                                                input=b"space and time", cwd=project).strip(), b"3")
        bundle.write_bytes(bundle.read_bytes()+b"changed")
        cli("verify", False)


if __name__ == "__main__":
    unittest.main()
