#!/usr/bin/env python3
"""branch-manager: Claude Code 플러그인용 브랜치 수명주기 관리 도구.

CLI   : start / status / done
Hooks : hook session-start | pre-edit | pre-bash | stop

표준 라이브러리만 사용합니다 (Python 3.8+).
"""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

VERSION = "0.1.0"

CONFIG_REL = ".claude/branch-manager.json"
DATA_REL = ".claude/branch-manager"
TASKS_REL = DATA_REL + "/tasks"
ARCHIVE_REL = DATA_REL + "/archive"

DEFAULT_CONFIG = {
    # 직접 수정·커밋을 막을 브랜치
    "protected": ["main", "master", "develop"],
    # 보호 브랜치에서 파일 수정 시: "deny"(차단) | "ask"(확인) | "off"
    "guard": "deny",
    # 위험한 git 명령(강제 푸시, branch -D, reset --hard 등) 실행 전 확인
    "gitGuard": True,
    # 브랜치 이름에 "/"가 없을 때 붙일 접두사
    "branchPrefix": "feat/",
    # 로컬 병합 방식: "no-ff" | "squash" | "ff"
    "mergeStyle": "no-ff",
    # 병합 후 작업 브랜치 삭제
    "deleteAfterMerge": True,
    # base가 보호 브랜치일 때도 로컬 병합 허용 (false면 PR 방식)
    "localMergeToProtected": False,
    # done 점검 때 실행할 테스트 명령 (예: "pytest -q")
    "testCommand": None,
    # 체크리스트 완료 + 커밋 완료 시 Claude가 마무리를 먼저 제안
    "suggestOnStop": True,
    # 체크리스트 파일을 git으로 추적 (false면 .git/info/exclude에 등록)
    "trackTasksInGit": False,
}

ITEM_RE = re.compile(r"^(\s*[-*]\s+\[)([ xX])(\]\s+)(.*)$")
META_ORDER = ["branch", "base", "goal", "status", "created", "merged", "merged_into", "pr_url"]


class BMError(Exception):
    pass


# --------------------------------------------------------------------------- git

def run_git(args, cwd):
    return subprocess.run(
        ["git"] + list(args),
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def git_out(args, cwd):
    p = run_git(args, cwd)
    return p.stdout.strip() if p.returncode == 0 else None


def git_ok(args, cwd):
    return run_git(args, cwd).returncode == 0


def git_must(args, cwd):
    p = run_git(args, cwd)
    if p.returncode != 0:
        detail = (p.stderr or p.stdout).strip()
        raise BMError("git {} 실패:\n{}".format(" ".join(args), detail))
    return p.stdout.strip()


def norm(path):
    return os.path.normcase(os.path.abspath(str(path)))


def is_within(child, parent):
    c, p = norm(child), norm(parent)
    return c == p or c.startswith(p.rstrip("\\/") + os.sep)


def now():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M")


# ------------------------------------------------------------------------- task

def branch_to_relpath(branch):
    parts = [re.sub(r'[<>:"|?*\\]', "_", p) for p in branch.split("/")]
    return Path(*parts[:-1]) / (parts[-1] + ".md")


class Task:
    def __init__(self, path, meta, body):
        self.path = Path(path)
        self.meta = meta
        self.body = body

    @classmethod
    def load(cls, path):
        path = Path(path)
        if not path.is_file():
            return None
        text = path.read_text(encoding="utf-8")
        lines = text.splitlines()
        meta, start = {}, 0
        if lines and lines[0].strip() == "---":
            for i in range(1, len(lines)):
                if lines[i].strip() == "---":
                    for raw in lines[1:i]:
                        if ":" in raw:
                            k, v = raw.split(":", 1)
                            meta[k.strip()] = v.strip()
                    start = i + 1
                    break
        body = "\n".join(lines[start:]).lstrip("\n")
        return cls(path, meta, body)

    @classmethod
    def new(cls, path, branch, base, goal, items):
        meta = {"branch": branch, "base": base, "goal": goal, "status": "in-progress", "created": now()}
        lines = ["# " + goal, "", "## 체크리스트", ""]
        lines += ["- [ ] " + it.strip() for it in items if it.strip()]
        if not items:
            lines.append("<!-- 할 일을 '- [ ] 항목' 형식으로 추가하세요 -->")
        lines += ["", "## 메모", ""]
        return cls(path, meta, "\n".join(lines))

    @property
    def branch(self):
        return self.meta.get("branch", "")

    @property
    def base(self):
        return self.meta.get("base", "")

    @property
    def goal(self):
        return self.meta.get("goal", "") or self.branch

    @property
    def status(self):
        return self.meta.get("status", "in-progress")

    def items(self):
        out = []
        for line in self.body.splitlines():
            m = ITEM_RE.match(line)
            if m:
                out.append((m.group(2) in "xX", m.group(4).strip()))
        return out

    def progress(self):
        its = self.items()
        return sum(1 for done, _ in its if done), len(its)

    def remaining(self):
        return [text for done, text in self.items() if not done]

    def render(self):
        keys = [k for k in META_ORDER if k in self.meta] + [k for k in self.meta if k not in META_ORDER]
        head = ["---"] + ["{}: {}".format(k, self.meta[k]) for k in keys] + ["---", ""]
        return "\n".join(head) + self.body.rstrip("\n") + "\n"

    def save(self, path=None):
        target = Path(path) if path else self.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.render(), encoding="utf-8")
        self.path = target


# ------------------------------------------------------------------------- repo

def load_config(root):
    cfg = dict(DEFAULT_CONFIG)
    path = Path(root) / CONFIG_REL
    if path.is_file():
        try:
            user = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(user, dict):
                cfg.update(user)
        except (ValueError, OSError) as e:
            cfg["_error"] = "{} 를 읽지 못해 기본 설정을 씁니다: {}".format(CONFIG_REL, e)
    return cfg


class Repo:
    def __init__(self, root):
        self.root = Path(root)
        self.config = load_config(self.root)

    @classmethod
    def find(cls, start=None):
        p = Path(start) if start else Path.cwd()
        while not p.exists() and p.parent != p:
            p = p.parent
        if p.is_file():
            p = p.parent
        top = git_out(["rev-parse", "--show-toplevel"], p)
        return cls(top) if top else None

    # git state
    def branch(self):
        return git_out(["symbolic-ref", "--quiet", "--short", "HEAD"], self.root)

    def has_commits(self):
        return git_ok(["rev-parse", "--verify", "--quiet", "HEAD"], self.root)

    def head(self):
        return git_out(["rev-parse", "HEAD"], self.root)

    def dirty_files(self):
        out = git_out(["status", "--porcelain"], self.root) or ""
        return [l for l in out.splitlines() if l.strip()]

    def branch_exists(self, name):
        return git_ok(["rev-parse", "--verify", "--quiet", "refs/heads/" + name], self.root)

    def is_protected(self, name):
        return bool(name) and name in self.config.get("protected", [])

    def git_dir_path(self, rel):
        out = git_out(["rev-parse", "--git-path", rel], self.root)
        p = Path(out) if out else self.root / ".git" / rel
        return p if p.is_absolute() else self.root / p

    # tasks
    def task_path(self, branch, archive=False):
        return self.root / (ARCHIVE_REL if archive else TASKS_REL) / branch_to_relpath(branch)

    def load_task(self, branch):
        return Task.load(self.task_path(branch)) if branch else None

    def tasks(self):
        base = self.root / TASKS_REL
        if not base.is_dir():
            return []
        out = [Task.load(p) for p in sorted(base.rglob("*.md"))]
        return [t for t in out if t and t.branch]

    def rel(self, path):
        return os.path.relpath(str(path), str(self.root)).replace("\\", "/")

    def ensure_excluded(self):
        if self.config.get("trackTasksInGit"):
            return
        exclude = self.git_dir_path("info/exclude")
        line = "/" + DATA_REL + "/"
        text = exclude.read_text(encoding="utf-8") if exclude.is_file() else ""
        if line not in text.splitlines():
            exclude.parent.mkdir(parents=True, exist_ok=True)
            sep = "" if not text or text.endswith("\n") else "\n"
            exclude.write_text(text + sep + "# branch-manager\n" + line + "\n", encoding="utf-8")

    # hook state
    def state_file(self):
        return self.git_dir_path("branch-manager-state.json")

    def load_state(self):
        try:
            return json.loads(self.state_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def save_state(self, state):
        self.state_file().write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    # remote
    def remote_url(self, remote="origin"):
        return git_out(["remote", "get-url", remote], self.root)


def require_repo():
    repo = Repo.find()
    if not repo:
        raise BMError("git 저장소가 아닙니다. 저장소 폴더 안에서 실행하세요.")
    if repo.config.get("_error"):
        print("[경고] " + repo.config["_error"], file=sys.stderr)
    return repo


def slugify(text):
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:40].strip("-") or "task-" + dt.datetime.now().strftime("%m%d-%H%M")


def github_compare_url(remote_url, base, branch, title="", body=""):
    if not remote_url:
        return None
    m = re.match(r"^(?:https?://(?:[^@/]+@)?github\.com/|git@github\.com:|ssh://git@github\.com/)"
                 r"([^/]+)/([^/]+?)(?:\.git)?/?$", remote_url.strip())
    if not m:
        return None
    url = "https://github.com/{}/{}/compare/{}...{}?expand=1".format(
        m.group(1), m.group(2), quote(base, safe=""), quote(branch, safe=""))
    if title:
        url += "&title=" + quote(title, safe="")
    if body:
        url += "&body=" + quote(body, safe="")
    return url


# ------------------------------------------------------------------- commands

def cmd_start(args):
    repo = require_repo()
    if not repo.has_commits():
        raise BMError("아직 커밋이 없는 저장소입니다. 초기 커밋을 먼저 만든 뒤 시작하세요.")
    current = repo.branch()
    base = args.base or current
    if not base:
        raise BMError("detached HEAD 상태입니다. --base 로 기준 브랜치를 지정하세요.")
    if not repo.branch_exists(base):
        raise BMError("기준 브랜치 '{}'가 없습니다.".format(base))

    goal = (args.goal or " ".join(args.words)).strip()
    if not goal and not args.branch:
        raise BMError("작업 내용(--goal)이나 브랜치 이름(--branch)이 필요합니다.")
    name = (args.branch or slugify(goal)).strip()
    if repo.is_protected(name):
        raise BMError("'{}'는 보호 브랜치 이름입니다.".format(name))
    prefix = repo.config.get("branchPrefix") or ""
    if "/" not in name and prefix:
        name = prefix + name
    if not git_ok(["check-ref-format", "--branch", name], repo.root):
        raise BMError("'{}'는 브랜치 이름으로 쓸 수 없습니다.".format(name))
    if repo.is_protected(name):
        raise BMError("'{}'는 보호 브랜치 이름입니다.".format(name))
    if repo.branch_exists(name):
        raise BMError("'{}' 브랜치가 이미 있습니다.".format(name))

    git_must(["switch", "-c", name] + ([base] if base != current else []), repo.root)
    task = Task.new(repo.task_path(name), name, base, goal or name, args.item or [])
    task.save()
    repo.ensure_excluded()

    print("브랜치 생성: {}  (base: {})".format(name, base))
    print("체크리스트: {}".format(repo.rel(task.path)))
    for _, text in task.items():
        print("  - [ ] " + text)
    print()
    print("항목을 끝낼 때마다 체크리스트 파일에서 [ ]를 [x]로 바꾸세요. 범위가 늘면 항목을 추가하세요.")
    print("모두 끝나면 /branch-manager:done (또는 branch-manager done) 으로 마무리합니다.")
    return 0


def _bar(done, total, width=10):
    if total == 0:
        return "-" * width
    fill = round(width * done / total)
    return "#" * fill + "." * (width - fill)


def cmd_status(args):
    repo = require_repo()
    br = repo.branch()
    print("현재 브랜치: {}{}".format(br or "(detached HEAD)", "  [보호]" if repo.is_protected(br) else ""))
    task = repo.load_task(br)
    if task:
        d, n = task.progress()
        print("작업: {}  (base: {})".format(task.goal, task.base))
        print("진행: {}/{}  [{}]  상태: {}".format(d, n, _bar(d, n), task.status))
        rem = task.remaining()
        if rem:
            print("남은 항목:")
            for t in rem:
                print("  - [ ] " + t)
        print("체크리스트: " + repo.rel(task.path))
    elif br and not repo.is_protected(br):
        print("이 브랜치는 branch-manager가 관리하지 않습니다.")
    dirty = repo.dirty_files()
    if dirty:
        print("커밋 안 된 변경: {}개 파일".format(len(dirty)))

    tasks = repo.tasks()
    if not tasks:
        return 0
    print()
    print("관리 중인 브랜치:")
    by_branch = {t.branch: t for t in tasks}
    children = {}
    for t in tasks:
        children.setdefault(t.base, []).append(t)
    roots = sorted(b for b in children if b not in by_branch)

    def walk(task, prefix, last):
        d, n = task.progress()
        notes = []
        if task.branch == br:
            notes.append("<- 현재")
        if task.status != "in-progress":
            notes.append(task.status)
        if not repo.branch_exists(task.branch):
            notes.append("브랜치 없음")
        print("{}{}{}  {}/{}  {}".format(prefix, "`- " if last else "|- ", task.branch, d, n, " ".join(notes)).rstrip())
        kids = sorted(children.get(task.branch, []), key=lambda t: t.branch)
        for i, k in enumerate(kids):
            walk(k, prefix + ("   " if last else "|  "), i == len(kids) - 1)

    for r in roots:
        print(r)
        kids = sorted(children[r], key=lambda t: t.branch)
        for i, k in enumerate(kids):
            walk(k, "", i == len(kids) - 1)
    return 0


def _conflicts(repo, base, branch):
    """(True, []) 충돌 없음 / (False, files) 충돌 / (None, []) 확인 불가."""
    p = run_git(["merge-tree", "--write-tree", "--name-only", "--no-messages", base, branch], repo.root)
    if p.returncode == 0:
        return True, []
    if p.returncode == 1:
        lines = p.stdout.splitlines()[1:]
        return False, [l for l in lines if l.strip()]
    return None, []


def cmd_done(args):
    repo = require_repo()
    cfg = repo.config
    branch = repo.branch()
    if not branch:
        raise BMError("detached HEAD 상태에서는 마무리할 수 없습니다.")
    if repo.is_protected(branch):
        raise BMError("'{}'는 보호 브랜치입니다. 작업 브랜치로 이동한 뒤 실행하세요.".format(branch))
    task = repo.load_task(branch)
    base = args.base or (task.base if task else "")
    if not base:
        raise BMError("'{}'의 base를 알 수 없습니다. --base 로 지정하세요.".format(branch))
    goal = task.goal if task else branch

    pr_mode = repo.is_protected(base) and not cfg.get("localMergeToProtected")
    style = cfg.get("mergeStyle", "no-ff")
    checks = []  # (ok, blocking, message)

    if not repo.branch_exists(base):
        checks.append((False, True, "base 브랜치 '{}'가 없습니다.".format(base)))

    dirty = repo.dirty_files()
    checks.append((not dirty, True, "커밋되지 않은 변경 없음" if not dirty
                   else "커밋되지 않은 변경 {}개 - 먼저 커밋하세요.".format(len(dirty))))

    if task:
        rem = task.remaining()
        d, n = task.progress()
        if n == 0:
            checks.append((True, False, "체크리스트 항목 없음"))
        elif rem:
            msg = "체크리스트 미완료 {}개: {}".format(len(rem), "; ".join(rem))
            checks.append((args.force, not args.force, msg + (" (--force로 무시)" if args.force else "")))
        else:
            checks.append((True, False, "체크리스트 {}/{} 완료".format(d, n)))
    else:
        checks.append((True, False, "체크리스트 없음 (branch-manager start로 만든 브랜치가 아님)"))

    test_cmd = cfg.get("testCommand")
    if test_cmd and not args.skip_tests:
        p = subprocess.run(test_cmd, shell=True, cwd=str(repo.root), capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        if p.returncode == 0:
            checks.append((True, True, "테스트 통과 ({})".format(test_cmd)))
        else:
            tail = "\n".join((p.stdout + p.stderr).strip().splitlines()[-15:])
            checks.append((False, True, "테스트 실패 ({})\n{}".format(test_cmd, tail)))

    if repo.branch_exists(base):
        ok, files = _conflicts(repo, base, branch)
        if ok is None:
            checks.append((True, False, "충돌 사전 확인 생략 (git 2.38 이상 필요)"))
        elif ok:
            checks.append((True, True, "'{}'와 충돌 없음".format(base)))
        else:
            checks.append((False, True, "'{}'와 충돌: {} - 먼저 `git merge {}`로 현재 브랜치에서 해결하세요."
                           .format(base, ", ".join(files) or "(파일 확인 불가)", base)))
        if not pr_mode and style == "ff" and not git_ok(["merge-base", "--is-ancestor", base, branch], repo.root):
            checks.append((False, True, "fast-forward 불가 ('{}'에 새 커밋이 있음)".format(base)))

    remote = None
    if pr_mode:
        remote = repo.remote_url("origin")
        if not remote:
            checks.append((False, True, "원격 'origin'이 없어 PR을 만들 수 없습니다."))

    kids = [t for t in repo.tasks() if t.base == branch and t.branch != branch]

    how = "PR (보호 브랜치)" if pr_mode else "로컬 병합 ({})".format(style)
    print("마무리 점검: {} -> {}  [{}]".format(branch, base, how))
    for ok, _, msg in checks:
        print("  [{}] {}".format("OK" if ok else "!!", msg))
    blocked = [c for c in checks if c[1] and not c[0]]
    if blocked:
        print()
        print("마무리할 수 없습니다. 위 [!!] 항목을 해결한 뒤 다시 실행하세요.")
        return 1

    if pr_mode:
        body = ""
        if task:
            body = "\n".join("- [{}] {}".format("x" if d else " ", t) for d, t in task.items())
        url = github_compare_url(remote, base, branch, goal, body)
        plan = ["git push -u origin " + branch, "PR 페이지 열기: " + (url or "(GitHub 원격이 아니라 URL을 만들 수 없음)")]
    else:
        plan = ["git switch " + base,
                {"squash": "git merge --squash {0} && git commit", "ff": "git merge --ff-only {0}"}
                .get(style, "git merge --no-ff {0}").format(branch)]
        if cfg.get("deleteAfterMerge", True):
            plan.append("git branch {} {}".format("-D" if style == "squash" else "-d", branch))
        if kids:
            plan.append("하위 브랜치 base 변경: {} -> {}".format(", ".join(k.branch for k in kids), base))
        if task:
            plan.append("체크리스트 보관: " + repo.rel(repo.task_path(branch, archive=True)))

    print()
    print("실행 계획:")
    for i, step in enumerate(plan, 1):
        print("  {}. {}".format(i, step))
    if not args.yes:
        print()
        print("준비 완료. 사용자 확인을 받은 뒤 `branch-manager done --yes` 로 실행하세요.")
        return 0

    print()
    if pr_mode:
        git_must(["push", "-u", "origin", branch], repo.root)
        if task:
            task.meta["status"] = "pr-open"
            if url:
                task.meta["pr_url"] = url
            task.save()
        print("푸시 완료: origin/{}".format(branch))
        if url:
            print("아래 링크에서 PR을 만드세요 (제목·본문이 채워져 있습니다):")
            print(url)
        print("PR이 병합되면 로컬 브랜치는 `git branch -d {}` 로 정리하세요.".format(branch))
        return 0

    _merge(repo, branch, base, style, goal, task)
    deleted = False
    if cfg.get("deleteAfterMerge", True):
        deleted = git_ok(["branch", "-D" if style == "squash" else "-d", branch], repo.root)
    for k in kids:
        k.meta["base"] = base
        k.save()
    if task:
        task.meta.update({"status": "merged", "merged": now(), "merged_into": base})
        src = task.path
        task.save(repo.task_path(branch, archive=True))
        try:
            src.unlink()
        except OSError:
            pass
        if cfg.get("trackTasksInGit"):
            run_git(["add", "-A", "--", DATA_REL], repo.root)
            if not git_ok(["diff", "--cached", "--quiet"], repo.root):
                run_git(["commit", "-m", "chore(branch-manager): archive task " + branch], repo.root)

    print("병합 완료: {} -> {} ({})".format(branch, base, style))
    print("브랜치 삭제: " + ("완료" if deleted else "안 함" if not cfg.get("deleteAfterMerge", True) else "실패 - 직접 확인하세요"))
    if kids:
        print("하위 브랜치 base 변경: " + ", ".join(k.branch for k in kids))
    print("현재 브랜치: " + (repo.branch() or "?"))
    return 0


def _merge(repo, branch, base, style, goal, task):
    git_must(["switch", base], repo.root)
    msg = "Merge {} into {}: {}".format(branch, base, goal)
    if task and task.items():
        msg += "\n\n" + "\n".join("- [{}] {}".format("x" if d else " ", t) for d, t in task.items())
    try:
        if style == "squash":
            git_must(["merge", "--squash", branch], repo.root)
            if not git_ok(["diff", "--cached", "--quiet"], repo.root):
                git_must(["commit", "-m", msg], repo.root)
        elif style == "ff":
            git_must(["merge", "--ff-only", branch], repo.root)
        else:
            git_must(["merge", "--no-ff", "-m", msg, branch], repo.root)
    except BMError:
        run_git(["merge", "--abort"], repo.root)
        run_git(["reset", "--merge"], repo.root)
        run_git(["switch", branch], repo.root)
        raise


# ----------------------------------------------------------------------- hooks

def read_hook_input():
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    try:
        data = json.loads(raw) if raw.strip() else {}
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False))


def pre_tool_decision(decision, reason):
    emit({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                 "permissionDecision": decision,
                                 "permissionDecisionReason": reason}})


START_HINT = 'branch-manager start --branch <type>/<english-kebab-name> --goal "<작업 요약>" --item "<할 일>" --item "..."'


def hook_pre_edit(data):
    ti = data.get("tool_input") or {}
    fp = ti.get("file_path") or ti.get("notebook_path")
    if not fp:
        return
    p = Path(fp)
    if not p.is_absolute():
        p = Path(data.get("cwd") or os.getcwd()) / p
    repo = Repo.find(p.parent)
    if not repo or repo.config.get("guard", "deny") == "off" or not is_within(p, repo.root):
        return
    rel = repo.rel(p)
    if rel == CONFIG_REL or rel.startswith(DATA_REL + "/") or rel.startswith(".git/"):
        return
    br = repo.branch()
    if not br or not repo.is_protected(br) or not repo.has_commits():
        return
    reason = ("[branch-manager] '{}'는 보호 브랜치라 파일을 직접 수정할 수 없습니다.\n"
              "작업 브랜치를 먼저 만든 뒤 다시 수정하세요:\n  {}\n"
              "(사용자는 /branch-manager:start <작업 내용> 으로도 만들 수 있습니다.)").format(br, START_HINT)
    pre_tool_decision("ask" if repo.config.get("guard") == "ask" else "deny", reason)


SEGMENT_RE = re.compile(r"&&|\|\||[;|\n]")
GIT_RE = re.compile(r"(?:^|\s)git(?:\s+-[cC]\s+\S+)*\s+([a-z][a-z-]*)(.*)$")
SHORT_F = re.compile(r"-[a-zA-Z]*f[a-zA-Z]*")


def risky_git_reasons(command, repo):
    cfg = repo.config if repo else DEFAULT_CONFIG
    protected = cfg.get("protected", [])
    br = repo.branch() if repo else None
    on_protected = bool(repo and br in protected and repo.has_commits())
    reasons = []
    for seg in SEGMENT_RE.split(command):
        m = GIT_RE.search(seg.strip())
        if not m:
            continue
        sub, toks = m.group(1), m.group(2).split()
        flags = [t for t in toks if t.startswith("-")]
        args = [t for t in toks if not t.startswith("-")]
        if sub == "push":
            if any(t.startswith("--force") or SHORT_F.fullmatch(t) for t in flags) or any(a.startswith("+") for a in args[1:]):
                reasons.append("강제 푸시는 원격 기록을 덮어씁니다.")
            refs = [a.split(":")[-1].lstrip("+").replace("refs/heads/", "") for a in args[1:]]
            hit = sorted(set(r for r in refs if r in protected))
            if hit or (not refs and on_protected and "--tags" not in flags):
                reasons.append("보호 브랜치({})로 직접 푸시합니다. 팀 프로젝트라면 PR을 쓰세요.".format(", ".join(hit or [br])))
        elif sub == "branch":
            if any(not t.startswith("--") and "D" in t for t in flags) or ("--delete" in flags and "--force" in flags):
                reasons.append("병합되지 않은 브랜치도 강제로 삭제합니다 (branch -D).")
        elif sub == "reset" and "--hard" in flags:
            reasons.append("커밋되지 않은 변경이 모두 사라집니다 (reset --hard).")
        elif sub == "clean" and any(t == "--force" or SHORT_F.fullmatch(t) for t in flags):
            reasons.append("추적되지 않은 파일이 삭제됩니다 (clean -f).")
        elif sub in ("commit", "merge", "rebase", "cherry-pick", "revert") and on_protected:
            if sub == "merge" and cfg.get("localMergeToProtected"):
                continue
            reasons.append("보호 브랜치 '{}'에서 직접 {} 합니다.".format(br, sub))
    seen = []
    for r in reasons:
        if r not in seen:
            seen.append(r)
    return seen


def hook_pre_bash(data):
    command = (data.get("tool_input") or {}).get("command") or ""
    if "git" not in command:
        return
    repo = Repo.find(data.get("cwd"))
    if repo and not repo.config.get("gitGuard", True):
        return
    reasons = risky_git_reasons(command, repo)
    if reasons:
        pre_tool_decision("ask", "[branch-manager] 확인이 필요한 git 명령입니다:\n- " + "\n- ".join(reasons))


def hook_stop(data):
    if data.get("stop_hook_active"):
        return
    repo = Repo.find(data.get("cwd"))
    if not repo or not repo.config.get("suggestOnStop", True):
        return
    br = repo.branch()
    if not br or repo.is_protected(br):
        return
    task = repo.load_task(br)
    if not task or task.status != "in-progress":
        return
    d, n = task.progress()
    if n == 0 or d < n or repo.dirty_files():
        return
    head = repo.head()
    state = repo.load_state()
    suggested = state.setdefault("suggested", {})
    if suggested.get(br) == head:
        return
    suggested[br] = head
    repo.save_state(state)
    pr = repo.is_protected(task.base) and not repo.config.get("localMergeToProtected")
    how = "PR을 올립니다(푸시 후 PR 링크 생성)" if pr else "병합하고 작업 브랜치를 정리합니다"
    emit({"decision": "block", "reason": (
        "[branch-manager] '{br}' 작업의 체크리스트 {n}개가 모두 완료되었고 변경 사항도 모두 커밋되었습니다. "
        "사용자에게 이 작업을 마무리할지 한 문장으로 물어보세요. 마무리하면 '{base}'(으)로 {how}. "
        "사용자가 동의하면 /branch-manager:done 절차를 따르세요: `branch-manager done`으로 점검하고, "
        "계획을 보여 준 뒤 확인을 받아 `branch-manager done --yes`를 실행합니다. 지금은 질문만 하고 다른 작업은 하지 마세요."
    ).format(br=br, n=n, base=task.base, how=how)})


def hook_session_start(data):
    repo = Repo.find(data.get("cwd"))
    if not repo:
        return
    br = repo.branch()
    lines = ["[branch-manager] 브랜치 관리 플러그인이 켜져 있습니다. 보호 브랜치: {}".format(
        ", ".join(repo.config.get("protected", [])))]
    task = repo.load_task(br)
    if br and repo.is_protected(br) and repo.has_commits():
        lines.append("- 현재 '{}'(보호 브랜치)입니다. 파일을 수정하기 전에 작업 브랜치를 만드세요: {}".format(br, START_HINT))
        active = [t for t in repo.tasks() if t.status == "in-progress"]
        if active:
            lines.append("- 진행 중인 작업 브랜치: " + ", ".join(
                "{} ({}/{})".format(t.branch, *t.progress()) for t in active))
    elif task:
        d, n = task.progress()
        lines.append("- 현재 작업: {} (브랜치 {}, base {}, 진행 {}/{})".format(task.goal, br, task.base, d, n))
        lines.append("- 체크리스트 파일: {} - 항목을 끝낼 때마다 [x]로 표시하고, 범위가 늘면 항목을 추가하세요.".format(repo.rel(task.path)))
        rem = task.remaining()
        if rem:
            lines.append("- 남은 항목: " + "; ".join(rem))
    lines.append("- 명령: `branch-manager status | start | done` (사용자용: /branch-manager:status, :start, :done)")
    emit({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "\n".join(lines)}})


HOOKS = {
    "session-start": hook_session_start,
    "pre-edit": hook_pre_edit,
    "pre-bash": hook_pre_bash,
    "stop": hook_stop,
}


def run_hook(name):
    try:
        HOOKS[name](read_hook_input())
    except Exception as e:  # 훅 오류로 사용자 작업을 막지 않는다
        print("[branch-manager] hook {} 오류: {}".format(name, e), file=sys.stderr)
    return 0


# ------------------------------------------------------------------------ main

def build_parser():
    ap = argparse.ArgumentParser(prog="branch-manager", description="작업 브랜치 수명주기 관리")
    ap.add_argument("--version", action="version", version=VERSION)
    sub = ap.add_subparsers(dest="cmd")

    s = sub.add_parser("start", help="작업 브랜치와 체크리스트 만들기")
    s.add_argument("words", nargs="*", help="작업 내용 (--goal 대신)")
    s.add_argument("--goal", help="작업 요약 (체크리스트 제목)")
    s.add_argument("--branch", help="브랜치 이름 (예: feat/login-ui)")
    s.add_argument("--base", help="기준 브랜치 (기본: 현재 브랜치)")
    s.add_argument("--item", action="append", help="체크리스트 항목 (여러 번 사용)")

    sub.add_parser("status", help="현재 작업과 브랜치 트리 보기")

    d = sub.add_parser("done", help="마무리 점검 / 병합 또는 PR")
    d.add_argument("--yes", action="store_true", help="점검 통과 시 실제로 실행")
    d.add_argument("--force", action="store_true", help="미완료 체크리스트 무시")
    d.add_argument("--skip-tests", action="store_true", help="testCommand 생략")
    d.add_argument("--base", help="병합 대상 브랜치 덮어쓰기")

    h = sub.add_parser("hook", help="Claude Code 훅 진입점")
    h.add_argument("name", choices=sorted(HOOKS))
    return ap


def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    if args.cmd == "hook":
        return run_hook(args.name)
    handlers = {"start": cmd_start, "status": cmd_status, "done": cmd_done}
    if args.cmd not in handlers:
        build_parser().print_help()
        return 0
    try:
        return handlers[args.cmd](args)
    except BMError as e:
        print("[branch-manager] " + str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
