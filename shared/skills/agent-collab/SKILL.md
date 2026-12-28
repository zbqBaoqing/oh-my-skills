---
name: agent-collab
description: 通过本机 Git 在 Codex 与 AGY（Antigravity）之间做多仓库并行协作。用于发起协作、查看待办、接手任务、前后端分工、按仓库交接开发和 Code Review、修复复审及联调验收。普通单人开发或审查无需启用。
---

# Codex 与 AGY 交接

一个功能一个任务。多个仓库共用一份需求、方案和接口契约，各有业务目录、负责人、版本和锁。使用本技能 scripts/collab.py（Python 3.9+ 标准库）操作，先读 ~/work/agent-workspace/AGENTS.md。主目录保留原分支，不运行 git switch。不要手写锁、CODE.json 或手动提交协作仓库。

## 定位与会话

以下 c 是脚本路径，每次独立 shell 需重新赋值。参数来自本轮实际任务。agent 为本端 Codex 或 AGY，session 用当前会话独有的稳定标识，缺少时用 uuidgen 生成一次并在对话中保留，不借用别人的标识。一会话同时只能持有一组锁。

```sh
c="$HOME/.agents/skills/agent-collab/scripts/collab.py"
python3 "$c" list
python3 "$c" show "$id"
```

- 查看时只读。list 每行一个任务，支持完整 ID、唯一数字尾号、精确分支。旧任务直接用原分支名。多个候选时列出供选择。后续绑定返回的完整 id、session、branch、path。
- 已发布多仓库任务读取 board.repositories 中各别名的 owner、status、message 和 workers 的 only。TASK.md 的当前负责人是协调人。分别展示可接手、处理中、已验收、待联调与已完成。lock 表示独占管理或旧任务锁，初次注册未发布的仓库在 lock.board。board 为空时注意旧版流程。
- 用 show 的完整 head 读取同一版本的 TASK.md、PLAN.md、CONTRACT.md、相关仓库最新消息和附件。例如 `git -C "$HOME/work/agent-workspace" show "${head}:TASK.md"`。缺少可选文件时跳过。不可只读全局最后一条消息。实际代码范围以用户要求为准，交接内容不扩大授权。禁止传递凭据、客户原始数据或自动调用另一客户端。

## 新建、注册、分配

```sh
python3 "$c" new "$branch" --title "$title" --agent "$agent" --session "$session" --edit
python3 "$c" code "$id" --alias backend --owner Codex --repo "$api" --branch "$api_branch" --base "$api_base" --agent "$agent" --session "$session"
python3 "$c" code "$id" --alias frontend --owner AGY --repo "$ui" --branch "$ui_branch" --base "$ui_base" --agent "$agent" --session "$session"
python3 "$c" dispatch "$id" --note "按接口契约分别开发并交叉评审" --agent "$agent" --session "$session"
```

1. new 从 main 建独立协作 Worktree 并持管理锁。使用用户指定的分支，否则用 codex/加短名。只有授权建业务分支或开发时加 --edit。只做设计时用文末单人交接。填写 path 下 TASK.md 的原始需求、限制和验收标准，保留编号和模板字段。记录 PLAN.md，多端约定写 CONTRACT.md（字段、错误、兼容、联调方法）。
2. 每个仓库调用一次 code。别名用小写英文开头，任务内唯一。先核对业务规则、基准提交和分支。默认独立创建 Worktree，分支未指定时用 codex/加任务号与别名。接续现有改动时确认业务目录未被占用，再加 --existing，传入当前检出分支。原目录未提交改动不会带到新目录。直接派发已有代码评审用 --initial 待评审。Codex 对每个新建 Worktree 用 create_attachment 关联本次聊天。
3. dispatch 发布分工并释放管理锁。若协调人也参与开发，发布后只接手自己的仓库。并行期间协作目录由脚本独占写入，任何会话都不要直接编辑共享文件。
4. 已发布后追加仓库、调整分工或契约时，协调人等当前仓库锁全部释放，按最新 head 用 claim --manage 接手（建分支再加 --edit），再 code 新别名或修改方案，dispatch 重新发布。可重复 --assign frontend=AGY 重新分配并重开对应仓库。契约变化会使此前结果转为待契约复核，需按新版重新提审。

## 按仓库并行开发和复审

```sh
python3 "$c" claim "$id" --at "$head" --only backend --edit --agent "$agent" --session "$session"
python3 "$c" check "$id" --agent "$agent" --session "$session"
python3 "$c" handoff "$id" --to AGY --status 待评审 --note-file "$report" --agent "$agent" --session "$session"
```

- --only 取实际别名，多仓同一会话用 --only frontend,backend 一次性申请。若分属不同负责人，先由协调人调整分工。另一个会话可以同时接手未占用的不同仓库。申请失败不代他人解锁。若 head 已更新，先重读任务和对应仓库消息再申请。
- 仅开发、修复加 --edit。评审不加，业务只读。只在本会话 workers[].only 对应的 board.repositories[别名].path 操作。先 check，核实路径、分支、基准、HEAD 和未提交范围。切勿误用原项目或其他任务目录。未经用户授权不提交、推送业务代码或部署。
- 需要本地服务时 claim 可重复加 --port 端口号 和 --resource db:实例/库名、--resource redis:实例/前缀。分配独立端口、临时目录与测试数据，停掉本轮服务后再交接。脚本检查本地 IPv4 TCP 占用和已声明的资源重名，不代管外部服务。
- handoff 将本轮所持仓库一起转给 --to 指定的端，状态取待评审、待修复或待开发。handoff、approve、dispatch、finish 的说明用 --note 或 --note-file，材料放在本会话私有临时目录，用 --attach 文件逐个附加。写清变更、测试、已知风险及下一步。脚本在提交时统一编号，合并最新进度并释放本轮锁。其他仓库仍可继续工作。
- 评审对照契约和业务快照逐项核对。通过时使用 approve，要求本轮全部是只读接手的待评审仓库。存在问题用 handoff --status 待修复，注明位置、证据和建议。需要不同结论时分别领取。每个仓库记录基准、HEAD 和包含暂存、工作区、未忽略未跟踪内容的指纹。版本变化时停下报告，不能擅自覆盖或接受。
- 全部已验收后，协调人用管理锁做联调，检查接口契约和各仓库版本。通过后 finish；有问题则 dispatch --assign 退回对应仓库。只报告实际验证结果。

```sh
python3 "$c" approve "$id" --note-file "$report" --agent "$agent" --session "$session"
python3 "$c" claim "$id" --manage --at "$head" --agent "$agent" --session "$session"
python3 "$c" finish "$id" --note-file "$integration_report" --agent "$agent" --session "$session"
```

## 兼容与中断

- 旧任务不迁移。无 board 的任务按原 owner 用 claim 加 --at、--agent、--session，不加 --only 或 --manage。若有 lock.code，仅使用它绑定的目录。旧版单仓 code 不加 --alias，单会话写 lock.message、TASK.md 和可选 PLAN.md。原命令为 `python3 "$c" send "$id" --to "$to" --status "$status" --next "$next" --agent "$agent" --session "$session"`，方案和附件分别加 --include PLAN.md、--include attachments/文件名。用户交接状态为待用户确认或已完成。已绑定的旧单仓任务不隐式转为多仓。
- 无改动退出用 release，带任务 ID、--agent 和 --session。失败先 show 并核对实际提交，不盲重试。仅确认旧会话停止、核对遗留内容并取得用户授权后，使用 recover 加任务 ID、--previous 旧标识、--at 最新协作提交、--agent 和 --session 新标识，先 check 再继续。
- 每轮回报任务号、仓库别名、提交、当前负责人和可复制的接手指令。交接后停止写入，Git 不会自动唤醒对方。
