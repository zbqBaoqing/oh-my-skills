#!/usr/bin/env python3
"""Local, cooperative Git handoffs. Requires Python 3.9+ and Git."""
import argparse
import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys

ROOT = Path.home() / "work/agent-workspace"
TREES = Path.home() / ".codex/worktrees"
AGENTS = ("Codex", "AGY")
STOP = ("待用户确认", "已完成")


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def raw(path, *args):
    return subprocess.check_output(["git", "--no-optional-locks", "-C", path, *args])


def git(path, *args):
    return raw(path, *args).decode().rstrip("\n")


def save(path, data):
    tmp = path.parent / ("." + path.name + "." + str(os.getpid()) + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(path)


def emit(data):
    print(json.dumps(data, ensure_ascii=False))


def field(text, name):
    return next((s.split("：", 1)[1].strip() for s in text.splitlines()
                 if s.startswith("- " + name + "：")), "")


def update(text, name, value):
    require(value.strip() and len(value.splitlines()) == 1, name + " 必须是非空单行")
    before, marker, after = text.partition("## 用户原始需求")
    prefix = "- " + name + "："
    require(before.count("\n" + prefix) == 1 and marker, "交接模板异常：" + name)
    return re.sub("^" + prefix + ".*$", lambda _: prefix + value, before, flags=re.M) + marker + after


def worktrees(path):
    result = {}
    for block in git(path, "worktree", "list", "--porcelain", "-z").split("\0\0"):
        items = dict(line.split(" ", 1) for line in block.split("\0") if " " in line)
        if "branch" in items:
            result[items["branch"].removeprefix("refs/heads/")] = items["worktree"]
    return result


def tasks():
    paths = worktrees(ROOT)
    refs = git(ROOT, "for-each-ref", "--format=%(refname:lstrip=2) %(objectname)", "refs/heads")
    for ref in refs.splitlines():
        branch, head = ref.split()
        if branch == "main" or not git(ROOT, "ls-tree", head, "--", "TASK.md"):
            continue
        text = git(ROOT, "show", head + ":TASK.md")
        header = text.partition("## 用户原始需求")[0]
        key = field(header, "任务 ID") or branch
        project = text.partition("\n## 业务项目\n")[2]
        yield dict(id=key, branch=branch, head=head, path=paths.get(branch),
                   title=text.partition("\n")[0], owner=field(header, "当前负责人"),
                   status=field(header, "状态"), next=field(header, "下一步"),
                   message=field(header, "最新消息"), project=field(project, "仓库路径"))


def locate(rows, key):
    hits = [t for t in rows if key in (t["id"], t["branch"]) or
            (key.isdigit() and t["id"].endswith("-" + key))]
    require(len(hits) == 1, "任务不存在或匹配不唯一，请用 list 核对完整 ID 或分支")
    return hits[0]


def check_tree(path, branch, head):
    require(Path(git(path, "rev-parse", "--show-toplevel")).resolve() == path.resolve()
            and git(path, "branch", "--show-current") == branch
            and git(path, "rev-parse", "HEAD") == head, "目录、分支或 HEAD 变化，请重新核对")


def create_tree(repo, key, branch, base=None):
    path = TREES / ("agent-" + key) / repo.name
    require(not path.exists(), "目标目录已存在：" + str(path))
    git(repo, "check-ref-format", "--branch", branch)
    args = ["-b", branch, str(path), base] if base else [str(path), branch]
    git(repo, "worktree", "add", *args)
    return path


def new(a, rows, state):
    require(not re.fullmatch(r"(?:[0-9]{8}-)?[0-9]+", a.task), "分支名不能与任务编号混淆")
    require(a.task != "main" and not any(a.task in (t["branch"], t["id"]) for t in rows),
            "分支或任务已存在")
    require(a.title.strip() and len(a.title.splitlines()) == 1, "请输入单行任务标题")
    day = datetime.date.today().strftime("%Y%m%d")
    counter = state / day
    n = int(counter.read_text()) + 1 if counter.exists() else 1
    while any(t["id"] == f"{day}-{n:03}" for t in rows):
        n += 1
    key = f"{day}-{n:03}"
    save(counter, n)
    path = create_tree(ROOT, key, a.task, "refs/heads/main")
    file = path / "TASK.md"
    text = file.read_text().split("\n", 1)[1].replace("## 交接状态\n", "## 交接状态\n\n- 任务 ID：" + key + "\n", 1)
    for name, value in [("发起方", a.agent), ("当前负责人", a.agent), ("状态", "编写中")]:
        text = update(text, name, value)
    file.write_text("# " + a.title + "\n" + text)
    git(path, "commit", "-qm", f"[{a.agent}] {key} {a.title}", "--", "TASK.md")
    return locate(list(tasks()), a.task)


def snapshot(project):
    p = Path(project["path"])
    head = git(p, "rev-parse", "HEAD")
    check_tree(p, project["branch"], head)
    digest = hashlib.sha256()
    for options in [[], ["--cached"]]:
        digest.update(raw(p, "diff", "--no-ext-diff", "--no-textconv", "--binary",
                          *options, head, "--"))
        digest.update(b"\0")
    for name in raw(p, "ls-files", "-z", "--others", "--exclude-standard").split(b"\0"):
        if not name:
            continue
        f = p / os.fsdecode(name)
        link = f.is_symlink()
        require(link or f.is_file(), "请单独检查未跟踪的嵌套仓库或特殊文件")
        data = os.readlink(bytes(f)) if link else f.read_bytes()
        digest.update(name + b"\0" + str(f.lstat().st_mode).encode() + hashlib.sha256(data).digest())
    check_tree(p, project["branch"], head)
    return dict(project, head=head, fingerprint=digest.hexdigest())


def bind(a, task, rows, locks):
    repo = Path(a.repo).expanduser().resolve()
    require(Path(git(repo, "rev-parse", "--show-toplevel")).resolve() == repo, "请提供业务仓库根目录")
    require(git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir") !=
            git(ROOT, "rev-parse", "--path-format=absolute", "--git-common-dir"), "不能绑定协作仓库")
    base = git(repo, "rev-parse", "--verify", "--end-of-options", a.base + "^{commit}")
    key = task["id"]
    if key == task["branch"]:
        key = hashlib.sha256(key.encode()).hexdigest()[:12]
    if a.alias:
        key += "-" + a.alias
    path = repo if a.existing else TREES / ("agent-" + key) / repo.name
    for t in rows:
        if t["status"] == "已完成":
            continue
        lock = locks.get(t["id"], {})
        board = lock.get("board") or board_at(t["head"])
        reserved = [r["path"] for r in board["repositories"].values()] if board else []
        if t["id"] != task["id"]:
            reserved.append(lock.get("code", {}).get("path"))
            if not board:
                reserved.append(t["project"])
        for other in filter(None, reserved):
            p = Path(other).expanduser().resolve()
            require(p != path and p not in path.parents and path not in p.parents,
                    "业务目录已被任务 " + t["id"] + " 使用")
    if not a.existing:
        create_tree(repo, key, a.branch, base)
    return snapshot(dict(path=str(path), branch=a.branch, base=base))


def next_message(path, agent):
    n = max([int(m[1]) for f in (path / "messages").iterdir()
             if (m := re.match(r"^(\d+)-", f.name))], default=0)
    return f"messages/{n+1:03}-{agent.lower()}.md"


def send(a, task, path, lock):
    message = lock["message"]
    files = ["TASK.md", message] + a.include
    require(a.status == a.status.strip() and a.status, "状态不能留空或带首尾空格")
    require((a.to == "用户") == (a.status in STOP), "用户交接须为待用户确认或已完成")
    require(a.agent != a.to, "请选择对方或用户")
    for name in a.include:
        require(name == "PLAN.md" or (name.startswith("attachments/") and ".." not in Path(name).parts), "只可附加方案或附件")
    text = (path / "TASK.md").read_text()
    require((field(text.partition("## 用户原始需求")[0], "任务 ID") or task["branch"]) == task["id"], "任务 ID 不符")
    for name, value in [("当前负责人", a.to), ("下一步", a.next), ("状态", a.status), ("最新消息", message)]:
        text = update(text, name, value)
    project = lock.get("code")
    if project:
        project = snapshot(project)
        require(lock["edit"] or project == lock["code"], "评审期间业务版本变化，停止交接")
        before, marker, section = text.partition("\n## 业务项目\n")
        require(marker, "缺业务项目章节")
        for k, v in [("仓库路径", project["path"]), ("业务分支", project["branch"]), ("基准提交", project["base"])]:
            section, count = re.subn("^- " + k + "：.*$", lambda _: "- " + k + "：" + v, section, count=1, flags=re.M)
            require(count, "缺业务项目字段 " + k)
        text = before + marker + section

    for name in files:
        f = path / name
        require(f.is_file() and f.resolve() == f and f.stat().st_size, "文件为空、缺失或路径异常：" + name)
    if project:
        files.append("CODE.json")
    changes = set(git(path, "ls-files", "--modified", "--others", "--exclude-standard", "-z").strip("\0").split("\0"))
    staged = set(git(path, "diff", "--cached", "--name-only", "-z").strip("\0").split("\0"))
    require(not ((changes | staged) - set(files) - {""}), "存在其他改动，请核对本轮文件")
    if staged - {""}:
        require(not git(path, "--literal-pathspecs", "diff", "--name-only", "--", *sorted(staged - {""})),
                "暂存后文件发生变化，请先核对")
    if project:
        require(not (path / "CODE.json").is_symlink(), "业务记录路径异常")
        save(path / "CODE.json", project)
    (path / "TASK.md").write_text(text)
    git(path, "--literal-pathspecs", "add", "--", *files)
    git(path, "diff", "--cached", "--check")
    check_tree(path, task["branch"], lock["head"])
    git(path, "--literal-pathspecs", "commit", "--only", "-qm", f"[{a.agent} -> {a.to}] {a.next}", "--", *files)
    require(git(path, "rev-parse", "HEAD^") == lock["head"] and
            git(path, "show", "HEAD:TASK.md") == text.rstrip("\n") and
            raw(path, "show", "HEAD:" + message) == (path / message).read_bytes(),
            "提交后校验失败，需人工核对")
    return locate(list(tasks()), task["branch"])


def board_at(head):
    if git(ROOT, "ls-tree", head, "--", "CODE.json"):
        data = json.loads(git(ROOT, "show", head + ":CODE.json"))
        if data.get("version") == 2:
            return data
    return None


def workers(locks, key):
    return {k: v for k, v in locks.items() if k.startswith(key + ":")}


def describe(t, locks):
    return dict(t, lock=locks.get(t["id"]), board=board_at(t["head"]),
                workers=list(workers(locks, t["id"]).values()))


def contract(path):
    f = path / "CONTRACT.md"
    require(not f.is_symlink(), "契约不可为符号链接")
    return hashlib.sha256(f.read_bytes()).hexdigest() if f.exists() else None


def resources(a, locks):
    names = set(a.resource)
    require(all(re.fullmatch(r"[a-z][a-z0-9_-]*:[^\s]+", x) and not x.startswith("port:") for x in names),
            "资源请用 db:实例/库名 等格式，端口请用 --port")
    for port in set(a.port):
        require(1 <= port <= 65535, "端口范围异常")
        names.add("port:" + str(port))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
    for other in locks.values():
        require(not names.intersection(other.get("resources", [])), "端口或共享资源已被占用")
    return sorted(names)


def add_repo(a, t, rows, locks, lock):
    require(a.alias and re.fullmatch(r"[a-z][a-z0-9_-]{0,39}", a.alias), "请指定小写仓库别名 --alias")
    require(a.existing or lock["edit"], "新建业务分支需 --edit")
    require("code" not in lock, "已有单仓库绑定，不能隐式迁移")
    board = lock.setdefault("board", dict(version=2, task_id=t["id"], coordinator=a.agent,
                                          repositories={}, contract=None))
    repos = board["repositories"]
    require(a.alias not in repos, "别名已绑定，不覆盖已有仓库")
    project = bind(a, t, rows, locks)
    repos[a.alias] = dict(project, source=str(Path(a.repo).expanduser().resolve()),
                          owner=a.owner or a.agent, status=a.initial, message=None)


def validate_repos(repos, aliases, edit=False):
    for name in aliases:
        project = repos[name]
        current = snapshot(project)
        require(edit or current == project, name + " 业务提交或未提交内容已变化")
        if edit:
            repos[name] = current


def start_multi(a, t, board, locks, path):
    key = t["id"]
    active = workers(locks, key)
    require(t["head"] == a.at and t["status"] not in STOP, "交接版本过期或已结束")
    require(not locks.get(key), "任务正在维护")
    require(not git(path, "status", "--porcelain"), "协作目录存在改动，暂停接手")
    require(contract(path) == board["contract"], "接口契约版本变化")
    binding = dict(agent=a.agent, session=a.session, branch=t["branch"], path=str(path),
                   head=t["head"], started=datetime.datetime.now().isoformat(timespec="seconds"),
                   resources=resources(a, locks), edit=a.edit)
    if a.manage:
        require(not active and a.agent == board["coordinator"], "尚有在办仓库或非协调人")
        validate_repos(board["repositories"], board["repositories"])
        locks[key] = dict(binding, board=board)
    else:
        require(a.only, "指定 --only frontend,backend 或 --manage")
        repos = board["repositories"]
        names = sorted(set(a.only.split(",")))
        busy = {name for w in active.values() for name in w["only"]}
        for name in names:
            require(name in repos and name not in busy, name + " 不存在或已锁定")
            require(repos[name]["owner"] == a.agent and repos[name]["status"] != "已验收",
                    name + " 未分配给本端或已验收")
            require(not a.edit or repos[name]["status"] != "待评审", "待评审仓库默认只读，请先返回修改意见")
        validate_repos(repos, names)
        locks[key + ":" + a.session] = dict(binding, only=names, contract=board["contract"])


def publish(a, t, path, board, lock, locks):
    # Only this guarded command allocates a message number and edits shared files.
    manage = "board" in lock
    require(manage == (a.cmd in ("dispatch", "finish")), "本轮锁的范围与命令不符")
    require(a.note.strip(), "缺少交接说明")
    repos = board["repositories"]
    require(repos, "尚未注册仓库")
    names = sorted(repos) if manage else lock["only"]
    changed = contract(path) != board["contract"]
    require(not changed or a.cmd == "dispatch", "契约已变化，禁止按旧版交接")
    validate_repos(repos, names, not manage and lock["edit"])
    msg = next_message(path, a.agent)
    if a.cmd == "dispatch":
        if changed:
            board["contract"] = contract(path)
            for project in repos.values():
                if project["message"]:
                    project.update(status="待契约复核", message=msg)
        for assignment in a.assign:
            alias, _, owner = assignment.partition("=")
            require(alias in repos and owner in AGENTS, "分配格式为 frontend=AGY")
            repos[alias].update(owner=owner, status="待开发", message=msg)
        for project in repos.values():
            if not project["message"]:
                project["message"] = msg
    elif a.cmd == "finish":
        require(all(r["status"] == "已验收" for r in repos.values()), "仍有仓库未完成验收")
    elif a.cmd == "approve":
        require(not lock["edit"] and all(repos[n]["status"] == "待评审" for n in names),
                "仅只读评审可验收")
        for n in names:
            repos[n].update(status="已验收", message=msg)
    else:
        for n in names:
            repos[n].update(owner=a.to, status=a.status, message=msg)
    ready = all(r["status"] == "已验收" for r in repos.values())
    owner = board["coordinator"]
    status = "待联调验收" if ready else "分仓协作中"
    summary = "；".join(f"{n} / {r['owner']} / {r['status']}" for n, r in repos.items())
    if a.cmd == "finish":
        owner, status = "用户", "已完成"
    changed_files = set(git(path, "ls-files", "-z", "--modified", "--others", "--exclude-standard").split("\0")) - {""}
    allowed = {"TASK.md", "PLAN.md", "CONTRACT.md"} if a.cmd == "dispatch" else set()
    require(changed_files <= allowed and not git(path, "diff", "--cached", "--name-only"),
            "协作目录有非本轮文件或暂存变更")
    for name in allowed | {"TASK.md", "CODE.json", "messages", "attachments"}:
        require((path / name).resolve() == path / name, "协作路径异常")
    text = (path / "TASK.md").read_text()
    require((field(text.partition("## 用户原始需求")[0], "任务 ID") or t["branch"]) == t["id"], "任务 ID 不符")
    for k, v in [("当前负责人", owner), ("状态", status), ("下一步", summary if a.cmd != "finish" else "用户验收"),
                 ("最新消息", msg)]:
        text = update(text, k, v)
    files = sorted(changed_files | {"TASK.md", "CODE.json", msg})
    table = ["", "## 分仓进度（自动生成）", ""]
    for alias, r in repos.items():
        table.append(f"- {alias} · {r['owner']} · {r['status']} · `{r['branch']}` · `{r['path']}`")
    text = text.partition("\n## 分仓进度（自动生成）\n")[0].rstrip() + "\n" + "\n".join(table) + "\n"
    label = ",".join(names)
    body = f"# {a.agent} · {a.cmd} · {label}\n\n{summary}\n\n{a.note.strip()}\n"
    content = {msg:body.encode(), "TASK.md": text.encode(),
               "CODE.json":(json.dumps(board, ensure_ascii=False, indent=2)+"\n").encode()}
    for i, src in enumerate(a.attach):
        dest = "attachments/" + Path(msg).stem + f"-{i}-" + Path(src).name
        require(not (path / dest).exists() and not (path / dest).is_symlink(), "同名附件已存在")
        content[dest] = Path(src).read_bytes()
        files.append(dest)
    require(not (path / msg).exists() and not (path / msg).is_symlink(), "消息已存在")
    check_tree(path, t["branch"], lock["head"])
    previous = {f:(path / f).read_bytes() if (path / f).exists() else None for f in content}
    try:
        for f, data in content.items():
            (path / f).write_bytes(data)
        git(path, "--literal-pathspecs", "add", "--", *files)
        git(path, "diff", "--cached", "--check")
        check_tree(path, t["branch"], t["head"])
        git(path, "--literal-pathspecs", "commit", "--only", "-qm", f"[{a.agent}] {a.cmd} {label}", "--", *files)
    except (OSError, subprocess.CalledProcessError):
        # Roll back only our own files on a rejected commit. Keep the author's drafts.
        check_tree(path, t["branch"], lock["head"])
        git(path, "--literal-pathspecs", "restore", "--staged", "--", *files)
        for f, old in previous.items():
            dest = path / f
            if dest.exists() and dest.read_bytes() == content[f]:
                if old is None:
                    dest.unlink()
                else:
                    dest.write_bytes(old)
        raise
    require(git(path,"rev-parse","HEAD^") == t["head"] and
            all(raw(path, "show", "HEAD:" + f) == value for f, value in content.items()),
            "提交后校验异常，先核对实际记录")
    result = locate(list(tasks()), t["branch"])
    for w in workers(locks, t["id"]).values():
        w["head"] = result["head"]
    return result


def multi_action(a, t, board, rows, locks, path):
    key = t["id"]
    if board:
        require(board["task_id"] == key, "协作版本的任务编号不符")
    if a.cmd == "claim":
        require(board, "尚未发布多仓库任务")
        start_multi(a, t, board, locks, path)
        return t
    session = a.previous if a.cmd == "recover" else a.session
    token = key if key in locks else key + ":" + session
    lock = locks.get(token)
    require(lock and lock["session"] == session and lock["agent"] == a.agent and
            lock["head"] == t["head"] and lock["path"] == str(path) and lock["branch"] == t["branch"],
            "会话、分支或交接版本不符")
    if a.cmd == "recover":
        require(a.at == t["head"], "旧锁不匹配")
        del locks[token]
        lock.update(session=a.session, started=datetime.datetime.now().isoformat(timespec="seconds"))
        locks[key if token == key else key + ":" + a.session] = lock
        return t
    if a.cmd == "code":
        require(token == key, "请由协调人注册仓库")
        add_repo(a, t, rows, locks, lock)
        return t
    active = lock.get("board", board)
    require(active, "尚未注册仓库")
    if "only" in lock:
        require(contract(path) == lock["contract"] == active["contract"], "契约变化，请停止交接")
    if a.cmd in ("check", "release"):
        if a.cmd == "release":
            require(active == board and not git(path, "status", "--porcelain"), "存在新绑定或协作改动")
        repos = active["repositories"]
        validate_repos(repos, lock.get("only", repos), a.cmd == "check" and lock["edit"] and "only" in lock)
    else:
        require(a.cmd in ("dispatch", "handoff", "approve", "finish"), "多仓库请用 dispatch/handoff/approve/finish")
        t = publish(a, t, path, active, lock, locks)
    if a.cmd != "check":
        del locks[token]
    return t


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="cmd", required=True)
    cmds.add_parser("list")
    for action in ("show", "new", "claim", "check", "code", "send", "release", "recover", "dispatch", "handoff", "approve", "finish"):
        p = cmds.add_parser(action)
        p.add_argument("task", help="任务 ID 或协作分支，new 时为新分支名")
        if action == "show":
            continue
        p.add_argument("--agent", choices=AGENTS, required=True)
        p.add_argument("--session", required=True)
        if action == "new":
            p.add_argument("--title", required=True)
        if action in ("claim", "recover"):
            p.add_argument("--at", required=True, help="show 显示的协作提交完整 SHA")
        if action in ("claim", "new"):
            p.add_argument("--edit", action="store_true", help="本轮允许修改业务代码")
        if action == "recover":
            p.add_argument("--previous", required=True, help="确认旧会话已退出后填写原会话标识")
        if action == "claim":
            scope = p.add_mutually_exclusive_group()
            scope.add_argument("--only")
            scope.add_argument("--manage", action="store_true")
            p.add_argument("--port", action="append", type=int, default=[])
            p.add_argument("--resource", action="append", default=[])
        if action in ("dispatch", "handoff", "approve", "finish"):
            note = p.add_mutually_exclusive_group(required=True)
            note.add_argument("--note")
            note.add_argument("--note-file")
            p.add_argument("--attach", action="append", default=[])
        if action == "dispatch":
            p.add_argument("--assign", action="append", default=[])
        if action == "handoff":
            p.add_argument("--to", choices=AGENTS, required=True)
            p.add_argument("--status", choices=["待开发", "待修复", "待评审"], required=True)
        if action == "code":
            p.add_argument("--alias")
            p.add_argument("--owner", choices=AGENTS)
            p.add_argument("--initial", choices=["待开发", "待评审"], default="待开发")
            p.add_argument("--repo", required=True)
            p.add_argument("--branch", required=True)
            p.add_argument("--base", required=True)
            p.add_argument("--existing", action="store_true")
        if action == "send":
            p.add_argument("--to", choices=AGENTS + ("用户",), required=True)
            p.add_argument("--next", required=True)
            p.add_argument("--status", required=True)
            p.add_argument("--include", action="append", default=[])
    a = parser.parse_args()
    if getattr(a, "note_file", None):
        a.note = Path(a.note_file).read_text()
    if a.cmd == "code":
        require(a.alias or (not a.owner and a.initial == "待开发"), "需指定 --alias")
    require(Path(git(ROOT, "rev-parse", "--show-toplevel")).resolve() == ROOT.resolve(), "协作仓库根目录不符")
    state = Path(git(ROOT, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "agent-collab"
    store = state / "locks.json"
    guard = None
    if a.cmd in ("list", "show") and (state / "guard").exists():
        guard = (state / "guard").open()
        fcntl.flock(guard, fcntl.LOCK_SH)
    if a.cmd not in ("list", "show"):
        require(a.session.strip(), "需要唯一的会话标识")
        state.mkdir(exist_ok=True)
        guard = (state / "guard").open("a")
        fcntl.flock(guard, fcntl.LOCK_EX)
    locks = json.loads(store.read_text()) if store.exists() else {}
    rows = list(tasks())
    if a.cmd in ("list", "show"):
        for t in rows if a.cmd == "list" else [locate(rows, a.task)]:
            emit(describe(t, locks))
        return
    if a.cmd in ("new", "claim", "recover"):
        require(not any(l["session"] == a.session for l in locks.values()), "会话已绑定，请先查看原任务")
    t = new(a, rows, state) if a.cmd == "new" else locate(rows, a.task)
    key = t["id"]
    require(key == t["branch"] or re.fullmatch(r"[0-9]{8}-[0-9]{3,}", key), "任务编号格式异常")
    lock = locks.get(key)
    require(sum(r["id"] == key for r in rows) <= 1, "任务 ID 重复，停止写入")
    board = board_at(t["head"])
    if (board or (lock and "board" in lock) or (a.cmd == "code" and a.alias)
            or a.cmd in ("dispatch", "handoff", "approve", "finish")
            or (a.cmd == "claim" and (a.manage or a.only))):
        require(t["path"], "协作 Worktree 缺失，需核对")
        path = Path(t["path"])
        check_tree(path, t["branch"], t["head"])
        t = multi_action(a, t, board, rows, locks, path)
        if a.cmd != "check":
            save(store, locks)
        emit(describe(t, locks))
        return
    require(t["owner"] == a.agent and t["status"] not in STOP, "当前任务不归该 Agent 处理")
    if a.cmd in ("claim", "recover"):
        require(t["head"] == a.at, "交接提交已变化，请重读")
        if a.cmd == "recover":
            require(lock and lock["session"] == a.previous and lock["head"] == a.at, "旧锁不匹配")
        else:
            require(not lock, "任务已锁定，禁止重复接手")
    elif a.cmd != "new":
        require(lock and lock["session"] == a.session and lock["agent"] == a.agent
                and lock["branch"] == t["branch"] and lock["head"] == t["head"], "会话、分支或起始提交不匹配")
    if not t["path"]:
        require(a.cmd == "claim", "工作目录缺失，先核对 Git worktree")
        t["path"] = str(create_tree(ROOT, hashlib.sha256(key.encode()).hexdigest()[:12], t["branch"]))
    path = Path(t["path"])
    check_tree(path, t["branch"], t["head"])
    if lock:
        require(lock["path"] == str(path), "协作目录已更换")
    if a.cmd in ("new", "claim", "release"):
        require(not git(path, "status", "--porcelain"), "协作目录存在未提交内容，请核对")
    if a.cmd in ("new", "claim"):
        lock = dict(agent=a.agent, path=str(path), session=a.session, branch=t["branch"], head=t["head"],
                    message=next_message(path, a.agent), edit=getattr(a, "edit", False),
                    started=datetime.datetime.now().isoformat(timespec="seconds"))
        if git(path, "ls-tree", t["head"], "--", "CODE.json"):
            lock["code"] = json.loads(git(path, "show", t["head"] + ":CODE.json"))
            require(snapshot(lock["code"]) == lock["code"], "业务提交或未提交改动已变化，不能按原版本接手")
        if a.cmd == "claim" and (a.port or a.resource):
            lock["resources"] = resources(a, locks)
        locks[key] = lock
    if a.cmd == "recover":
        require(lock["branch"] == t["branch"] and lock["agent"] == a.agent, "原锁与任务不符")
        lock.update(session=a.session, started=datetime.datetime.now().isoformat(timespec="seconds"))
    if a.cmd == "code":
        require("code" not in lock, "已绑定业务目录")
        require(a.existing or lock["edit"], "只读任务不能新建业务分支")
        lock["code"] = bind(a, t, rows, locks)
    if a.cmd == "check" and "code" in lock:
        current = snapshot(lock["code"])
        require(lock["edit"] or current == lock["code"], "评审期间业务版本变化，停止交接")
    if a.cmd == "send":
        t = send(a, t, path, lock)
    if a.cmd in ("send", "release"):
        if a.cmd == "release" and "code" in lock:
            require(snapshot(lock["code"]) == lock["code"] and
                    git(path, "ls-tree", t["head"], "--", "CODE.json"),
                    "新绑定或业务内容已变动，请先交接，保留锁")
        del locks[key]
    if a.cmd != "check":
        save(store, locks)
    emit(dict(t, lock=locks.get(key)))


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.CalledProcessError, ValueError) as e:
        sys.exit(str(e))
