"""branch-manager 통합 테스트: 임시 git 저장소에서 CLI와 훅을 실제로 실행합니다.

실행: python -m unittest discover -s tests -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BM = ROOT / "scripts" / "bm.py"
sys.path.insert(0, str(ROOT / "scripts"))
import bm  # noqa: E402

ENV = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8",
           GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")


def git(cwd, *args, check=True):
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=ENV)
    if check and p.returncode != 0:
        raise AssertionError("git {} 실패: {}".format(args, p.stderr))
    return p.stdout.strip()


class RepoCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.dir = Path(self._tmp.name) / "repo"
        self.dir.mkdir()
        git(self.dir, "init", "-q", "-b", "main")
        git(self.dir, "config", "user.name", "tester")
        git(self.dir, "config", "user.email", "tester@example.com")
        git(self.dir, "config", "commit.gpgsign", "false")

    def tearDown(self):
        self._tmp.cleanup()

    # helpers
    def commit(self, name, content="x", msg=None):
        f = self.dir / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(content, encoding="utf-8")
        git(self.dir, "add", "-A")
        git(self.dir, "commit", "-q", "-m", msg or "add " + name)

    def cli(self, *args):
        p = subprocess.run([sys.executable, str(BM), *args], cwd=self.dir, capture_output=True,
                           text=True, encoding="utf-8", env=ENV)
        return p.returncode, p.stdout + p.stderr

    def hook(self, name, payload):
        payload.setdefault("cwd", str(self.dir))
        p = subprocess.run([sys.executable, str(BM), "hook", name], cwd=self.dir, capture_output=True,
                           text=True, encoding="utf-8", env=ENV, input=json.dumps(payload))
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout) if p.stdout.strip() else None

    def branch(self):
        return git(self.dir, "symbolic-ref", "--short", "HEAD")

    def task_file(self, branch, archive=False):
        rel = bm.ARCHIVE_REL if archive else bm.TASKS_REL
        return self.dir / rel / bm.branch_to_relpath(branch)

    def check_all(self, branch):
        f = self.task_file(branch)
        f.write_text(f.read_text(encoding="utf-8").replace("- [ ]", "- [x]"), encoding="utf-8")

    def config(self, **kw):
        f = self.dir / bm.CONFIG_REL
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(kw), encoding="utf-8")
        git(self.dir, "add", "-A")
        git(self.dir, "commit", "-q", "-m", "config")


class PreEditHook(RepoCase):
    def decision(self, rel):
        out = self.hook("pre-edit", {"tool_name": "Edit", "tool_input": {"file_path": str(self.dir / rel)}})
        return out and out["hookSpecificOutput"]["permissionDecision"]

    def test_allows_initial_commit_on_unborn_main(self):
        self.assertIsNone(self.decision("a.py"))

    def test_denies_edit_on_protected_branch(self):
        self.commit("a.py")
        self.assertEqual(self.decision("a.py"), "deny")
        self.assertEqual(self.decision("new/dir/b.py"), "deny")

    def test_allows_task_files_and_config_on_protected(self):
        self.commit("a.py")
        self.assertIsNone(self.decision(".claude/branch-manager/tasks/feat/x.md"))
        self.assertIsNone(self.decision(".claude/branch-manager.json"))

    def test_allows_on_feature_branch(self):
        self.commit("a.py")
        git(self.dir, "switch", "-q", "-c", "feat/x")
        self.assertIsNone(self.decision("a.py"))

    def test_ask_and_off_modes(self):
        self.commit("a.py")
        self.config(guard="ask")
        self.assertEqual(self.decision("a.py"), "ask")
        self.config(guard="off")
        self.assertIsNone(self.decision("a.py"))

    def test_ignores_files_outside_repo(self):
        self.commit("a.py")
        out = self.hook("pre-edit", {"tool_input": {"file_path": str(Path(self._tmp.name) / "other.txt")}})
        self.assertIsNone(out)


class PreBashHook(RepoCase):
    def reasons(self, command):
        out = self.hook("pre-bash", {"tool_name": "Bash", "tool_input": {"command": command}})
        return out["hookSpecificOutput"]["permissionDecisionReason"] if out else None

    def setUp(self):
        super().setUp()
        self.commit("a.py")

    def test_risky_commands_ask(self):
        git(self.dir, "switch", "-q", "-c", "feat/x")
        for cmd in ["git push --force origin feat/x", "git push -f", "git push origin +feat/x",
                    "git branch -D feat/y", "git reset --hard HEAD~1", "git clean -fd",
                    "cd sub && git push origin main", "git -C . push origin HEAD:main"]:
            self.assertIsNotNone(self.reasons(cmd), cmd)

    def test_safe_commands_pass(self):
        git(self.dir, "switch", "-q", "-c", "feat/x")
        for cmd in ["git status", "git push -u origin feat/x", "git branch -d feat/y",
                    "git commit -m 'msg'", "git log --oneline", "ls -la", "echo digit"]:
            self.assertIsNone(self.reasons(cmd), cmd)

    def test_commit_on_protected_asks(self):
        self.assertIn("commit", self.reasons("git add -A && git commit -m x"))
        self.assertIsNotNone(self.reasons("git push"))

    def test_git_guard_off(self):
        self.config(gitGuard=False)
        self.assertIsNone(self.reasons("git push --force"))


class StartAndStatus(RepoCase):
    def setUp(self):
        super().setUp()
        self.commit("a.py")

    def test_start_creates_branch_and_checklist(self):
        rc, out = self.cli("start", "--branch", "login-ui", "--goal", "로그인 UI", "--item", "폼", "--item", "검증")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.branch(), "feat/login-ui")  # 접두사 자동
        task = bm.Task.load(self.task_file("feat/login-ui"))
        self.assertEqual(task.base, "main")
        self.assertEqual(task.goal, "로그인 UI")
        self.assertEqual(task.progress(), (0, 2))
        # 체크리스트는 기본적으로 git에서 제외된다
        self.assertEqual(git(self.dir, "status", "--porcelain"), "")

    def test_derived_branch_tracks_parent(self):
        self.cli("start", "--branch", "feat/login", "--goal", "로그인")
        self.cli("start", "--branch", "feat/login-ui", "--goal", "로그인 UI")
        self.assertEqual(bm.Task.load(self.task_file("feat/login-ui")).base, "feat/login")
        rc, out = self.cli("status")
        self.assertEqual(rc, 0)
        self.assertIn("feat/login-ui", out)
        self.assertIn("<- 현재", out)

    def test_start_rejects_bad_input(self):
        self.assertEqual(self.cli("start", "--branch", "main")[0], 1)
        self.assertEqual(self.cli("start")[0], 1)
        self.cli("start", "--branch", "feat/a", "--goal", "a")
        self.assertEqual(self.cli("start", "--branch", "feat/a", "--goal", "a")[0], 1)

    def test_korean_goal_gets_fallback_slug(self):
        rc, out = self.cli("start", "로그인", "기능")
        self.assertEqual(rc, 0, out)
        self.assertTrue(self.branch().startswith("feat/task-"))


class Done(RepoCase):
    def setUp(self):
        super().setUp()
        self.commit("a.py")

    def start(self, branch, *items, base=None):
        args = ["start", "--branch", branch, "--goal", branch]
        for it in items:
            args += ["--item", it]
        if base:
            args += ["--base", base]
        rc, out = self.cli(*args)
        self.assertEqual(rc, 0, out)

    def test_blocks_on_unchecked_and_dirty(self):
        self.start("feat/p")
        self.start("feat/c", "할 일")
        (self.dir / "b.py").write_text("y", encoding="utf-8")
        rc, out = self.cli("done")
        self.assertEqual(rc, 1)
        self.assertIn("커밋되지 않은 변경", out)
        self.assertIn("체크리스트 미완료", out)
        self.assertEqual(self.branch(), "feat/c")

    def test_check_only_without_yes(self):
        self.start("feat/p")
        self.start("feat/c", "할 일")
        self.check_all("feat/c")
        self.commit("c.py")
        rc, out = self.cli("done")
        self.assertEqual(rc, 0, out)
        self.assertIn("--yes", out)
        self.assertEqual(self.branch(), "feat/c")

    def test_merge_into_parent_and_cleanup(self):
        self.start("feat/p")
        self.start("feat/c", "할 일")
        self.start("feat/gc", base="feat/c")
        git(self.dir, "switch", "-q", "feat/c")
        self.check_all("feat/c")
        self.commit("c.py")
        rc, out = self.cli("done", "--yes")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.branch(), "feat/p")
        self.assertTrue((self.dir / "c.py").exists())
        self.assertEqual(git(self.dir, "branch", "--list", "feat/c"), "")
        self.assertFalse(self.task_file("feat/c").exists())
        archived = bm.Task.load(self.task_file("feat/c", archive=True))
        self.assertEqual(archived.status, "merged")
        # 손자 브랜치는 부모의 부모로 다시 연결된다
        self.assertEqual(bm.Task.load(self.task_file("feat/gc")).base, "feat/p")
        # no-ff 병합 커밋
        self.assertIn("Merge feat/c into feat/p", git(self.dir, "log", "-1", "--format=%s"))

    def test_squash_style(self):
        self.config(mergeStyle="squash")
        self.start("feat/p")
        self.start("feat/c")
        self.commit("c1.py")
        self.commit("c2.py")
        rc, out = self.cli("done", "--yes")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.branch(), "feat/p")
        self.assertEqual(git(self.dir, "branch", "--list", "feat/c"), "")
        self.assertEqual(git(self.dir, "log", "-1", "--format=%P").count(" "), 0)  # 부모 1개

    def test_conflict_is_reported_before_merge(self):
        self.start("feat/p")
        self.start("feat/c")
        self.commit("a.py", "child")
        git(self.dir, "switch", "-q", "feat/p")
        self.commit("a.py", "parent")
        git(self.dir, "switch", "-q", "feat/c")
        rc, out = self.cli("done", "--yes")
        self.assertEqual(rc, 1, out)
        self.assertIn("충돌", out)
        self.assertEqual(self.branch(), "feat/c")

    def test_failing_test_command_blocks(self):
        self.config(testCommand='python -c "import sys; sys.exit(3)"')
        self.start("feat/p")
        self.start("feat/c")
        rc, out = self.cli("done")
        self.assertEqual(rc, 1)
        self.assertIn("테스트 실패", out)
        self.assertEqual(self.cli("done", "--skip-tests")[0], 0)

    def test_protected_base_uses_pr_mode(self):
        self.start("feat/c", "할 일")
        self.check_all("feat/c")
        self.commit("c.py")
        rc, out = self.cli("done")
        self.assertEqual(rc, 1)  # origin 없음
        self.assertIn("origin", out)

        remote = Path(self._tmp.name) / "remote.git"
        git(Path(self._tmp.name), "init", "-q", "--bare", str(remote))
        git(self.dir, "remote", "add", "origin", str(remote))
        rc, out = self.cli("done", "--yes")
        self.assertEqual(rc, 0, out)
        self.assertIn("푸시 완료", out)
        self.assertEqual(self.branch(), "feat/c")  # PR 모드는 브랜치를 유지
        self.assertTrue(git(remote, "branch", "--list", "feat/c"))
        self.assertEqual(bm.Task.load(self.task_file("feat/c")).status, "pr-open")


class StopAndSessionHooks(RepoCase):
    def setUp(self):
        super().setUp()
        self.commit("a.py")

    def test_stop_suggests_once_when_ready(self):
        self.cli("start", "--branch", "feat/c", "--goal", "c", "--item", "할 일")
        self.assertIsNone(self.hook("stop", {}))  # 미완료
        self.check_all("feat/c")
        (self.dir / "b.py").write_text("y", encoding="utf-8")
        self.assertIsNone(self.hook("stop", {}))  # 커밋 안 됨
        self.commit("b.py", "y")
        out = self.hook("stop", {})
        self.assertEqual(out["decision"], "block")
        self.assertIn("PR", out["reason"])  # base가 main
        self.assertIsNone(self.hook("stop", {}))  # 같은 커밋에서 반복하지 않음
        self.assertIsNone(self.hook("stop", {"stop_hook_active": True}))

    def test_session_start_context(self):
        out = self.hook("session-start", {})
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("보호 브랜치", ctx)
        self.cli("start", "--branch", "feat/c", "--goal", "결제", "--item", "카드 입력")
        ctx = self.hook("session-start", {})["hookSpecificOutput"]["additionalContext"]
        self.assertIn("결제", ctx)
        self.assertIn("카드 입력", ctx)

    def test_hooks_silent_outside_repo(self):
        outside = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        try:
            for name in ("session-start", "stop", "pre-bash"):
                payload = {"cwd": outside.name, "tool_input": {"command": "git push -f"}}
                p = subprocess.run([sys.executable, str(BM), "hook", name], cwd=outside.name, input=json.dumps(payload),
                                   capture_output=True, text=True, encoding="utf-8", env=ENV)
                self.assertEqual(p.returncode, 0)
        finally:
            outside.cleanup()


class Units(unittest.TestCase):
    def test_compare_url(self):
        for remote in ["https://github.com/o/r.git", "git@github.com:o/r.git", "https://github.com/o/r"]:
            self.assertEqual(bm.github_compare_url(remote, "main", "feat/x"),
                             "https://github.com/o/r/compare/main...feat%2Fx?expand=1")
        self.assertIsNone(bm.github_compare_url("https://gitlab.com/o/r.git", "main", "x"))
        self.assertIn("&title=%EB%A1%9C", bm.github_compare_url("git@github.com:o/r.git", "main", "x", "로그인"))

    def test_task_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            t = bm.Task.new(Path(d) / "t.md", "feat/x", "main", "목표", ["a", "b"])
            t.save()
            t2 = bm.Task.load(t.path)
            self.assertEqual((t2.branch, t2.base, t2.goal, t2.progress()), ("feat/x", "main", "목표", (0, 2)))


if __name__ == "__main__":
    unittest.main()
