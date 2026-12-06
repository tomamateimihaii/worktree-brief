import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "src" / "worktree_brief.py"


class WorktreeBriefTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo = self.root / "main checkout"
        self.env = os.environ.copy()
        for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
            self.env.pop(name, None)
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        self.git(self.root, "init", "-q", "--initial-branch=main", str(self.repo))
        self.git(self.repo, "config", "user.name", "Worktree Brief Test")
        self.git(self.repo, "config", "user.email", "test@example.test")

    def git(self, path, *args, check=True):
        result = subprocess.run(
            ["git", "-C", str(path), *args],
            env=self.env,
            capture_output=True,
        )
        if check and result.returncode:
            self.fail(f"git {args} failed: {result.stderr.decode(errors='replace')}")
        return result

    def commit_file(self, path, name, content):
        (path / name).write_text(content, encoding="utf-8")
        self.git(path, "add", "--", name)
        self.git(path, "commit", "-qm", f"Update {name}")

    def cli(self, path=None, output_format="json", extra_env=None):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--repo", str(path or self.repo), "--format", output_format],
            env={**self.env, **(extra_env or {})},
            capture_output=True,
            encoding="utf-8",
        )

    def report(self, path=None, expected_code=0, extra_env=None):
        result = self.cli(path, extra_env=extra_env)
        self.assertEqual(result.returncode, expected_code, result.stderr)
        return json.loads(result.stdout)["worktrees"]

    def test_scans_linked_checkout_with_rename_and_untracked_files(self):
        original = "1 M. old file.txt"
        self.commit_file(self.repo, original, "original")
        linked_path = self.root / "feature résumé"
        self.git(self.repo, "worktree", "add", "-qb", "feature", str(linked_path))
        self.git(self.repo, "worktree", "lock", "--reason", "Paused for review", str(linked_path))
        self.git(linked_path, "mv", original, "new file.txt")
        (linked_path / "new file.txt").write_text("extra edit", encoding="utf-8")
        untracked = linked_path / "notes"
        untracked.mkdir()
        for name in ("first.txt", "second.txt"):
            (untracked / name).write_text(name, encoding="utf-8")
        git_index = self.git(linked_path, "rev-parse", "--path-format=absolute", "--git-path", "index")
        index_path = Path(git_index.stdout.decode("utf-8").strip())
        index_modified = index_path.stat().st_mtime_ns

        main, linked = self.report(
            path=linked_path,
            extra_env={"GIT_DIR": str(self.repo / ".git"), "GIT_WORK_TREE": str(self.repo)},
        )
        self.assertEqual(main["branch"], "main")
        self.assertEqual(main["status"]["staged"], 0)
        self.assertEqual(Path(linked["path"]), linked_path)
        self.assertEqual(linked["lock_reason"], "Paused for review")
        self.assertEqual(linked["status"]["staged"], 1)
        self.assertEqual(linked["status"]["unstaged"], 1)
        self.assertEqual(linked["status"]["untracked"], 2)
        self.assertEqual(index_path.stat().st_mtime_ns, index_modified)

    def test_reports_branch_divergence_and_markdown(self):
        self.commit_file(self.repo, "base.txt", "base")
        upstream = self.root / "tracking branch"
        self.git(self.repo, "worktree", "add", "-qb", "tracking", str(upstream))
        self.git(self.repo, "branch", "--set-upstream-to=tracking", "main")
        self.commit_file(self.repo, "local.txt", "local")
        self.commit_file(upstream, "upstream.txt", "upstream")

        main = self.report()[0]
        self.assertEqual(main["status"]["upstream"], "tracking")
        self.assertEqual(main["status"]["ahead"], 1)
        self.assertEqual(main["status"]["behind"], 1)
        markdown = self.cli(output_format="markdown")
        self.assertEqual(markdown.returncode, 0, markdown.stderr)
        self.assertIn("(+1/-1)", markdown.stdout)

    def test_conflict_counts_once(self):
        self.commit_file(self.repo, "conflict.txt", "base\n")
        other = self.root / "other checkout"
        self.git(self.repo, "worktree", "add", "-qb", "other", str(other))
        self.commit_file(self.repo, "conflict.txt", "main change\n")
        self.commit_file(other, "conflict.txt", "other change\n")
        merge = self.git(self.repo, "merge", "other", check=False)
        self.assertNotEqual(merge.returncode, 0)

        status = self.report()[0]["status"]
        self.assertEqual(status["conflicted"], 1)
        self.assertEqual(status["staged"], 0)
        self.assertEqual(status["unstaged"], 0)

    def test_detached_and_prunable_entries(self):
        self.commit_file(self.repo, "base.txt", "base")
        detached = self.root / "detached checkout"
        stale = self.root / "stale checkout"
        self.git(self.repo, "worktree", "add", "-q", "--detach", str(detached))
        self.git(self.repo, "worktree", "add", "-qb", "stale", str(stale))
        stale.rename(self.root / "moved checkout")

        worktrees = {Path(tree["path"]): tree for tree in self.report()}
        self.assertTrue(worktrees[detached]["detached"])
        self.assertIsNone(worktrees[detached]["branch"])
        self.assertIsNotNone(worktrees[stale]["prune_reason"])
        self.assertIsNone(worktrees[stale]["status"])

    def test_keeps_available_status_when_a_locked_checkout_is_missing(self):
        self.commit_file(self.repo, "base.txt", "base")
        missing = self.root / "portable checkout"
        self.git(self.repo, "worktree", "add", "-qb", "portable", str(missing))
        self.git(self.repo, "worktree", "lock", "--reason", "External drive", str(missing))
        missing.rename(self.root / "disconnected checkout")

        main, portable = self.report(expected_code=1)
        self.assertIsNotNone(main["status"])
        self.assertEqual(portable["lock_reason"], "External drive")
        self.assertIsNotNone(portable["error"])
        self.assertIsNone(portable["status"])

    def test_literal_detached_branch_name(self):
        self.commit_file(self.repo, "base.txt", "base")
        self.git(self.repo, "branch", "-m", "(detached)")
        worktree = self.report()[0]
        self.assertEqual(worktree["branch"], "(detached)")
        self.assertFalse(worktree["detached"])

    def test_bare_and_unborn_repositories(self):
        unborn = self.report()[0]
        self.assertEqual(unborn["branch"], "main")
        self.assertIsNone(unborn["head"])
        bare_path = self.root / "bare.git"
        self.git(self.root, "init", "-q", "--bare", str(bare_path))
        bare = self.report(bare_path)[0]
        self.assertTrue(bare["bare"])
        self.assertIsNone(bare["status"])

    def test_invalid_repo_fails_without_a_report(self):
        result = self.cli(self.root)
        self.assertEqual(result.returncode, 2)
        self.assertIn("worktree-brief", result.stderr)
        self.assertEqual(result.stdout, "")
