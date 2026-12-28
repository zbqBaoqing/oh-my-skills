# oh-my-skills

## Codex

[Flashcat Product Designer](codex/skills/flashcat-product-designer/SKILL.md) 用于 Flashcat 和夜莺的产品设计、交互原型与体验评审。设计定稿后用 `/plan` 制定开发计划，用户确认后再开发。开发完成后可用 `$agent-collab` 将改动交给 AGY 评审。

仅在 Codex 中安装 [codex/skills/flashcat-product-designer](codex/skills/flashcat-product-designer/) 目录，保留其中的 `agents/openai.yaml`。在 Codex 中输入 `$flashcat-product-designer` 即可使用。技能引用的设计工具和协作技能需按需另行安装。

AGY（Antigravity）已有同名插件，请沿用下方 AGY 版，避免将 Codex 版装入共享技能目录。

## AGY (Antigravity)

[Flashcat Product Designer](agy/plugins/flashcat-product-designer/skills/flashcat-product-designer/SKILL.md) 是面向 Antigravity（AGY）的插件版技能，用于 Flashcat 和夜莺的产品设计、交互原型与体验评审，并适配了 AGY 本地浏览器、内置生图与本地原型流程。设计定稿后推荐通过 `/plan /grill-me` 推进后端开发计划；设计定稿或代码开发验证完成后，会主动提醒按需使用 `/agent-collab` 交由 Codex 做 Code Review，或交由 AGY/Codex 接手实现代码、多仓分工与联调验收。

仅在 AGY 插件目录 `~/.gemini/config/plugins/flashcat-product-designer/` 中安装 [agy/plugins/flashcat-product-designer](agy/plugins/flashcat-product-designer/)，保留其中的 `plugin.json` 与 `skills/flashcat-product-designer/SKILL.md`。技能引用的同级配套技能（如 `cat-ui-rule`、`cat-table`、`create-prd` 等）、`vendor/` 设计工具以及 `/agent-collab` 需按需另行安装，不要与 Codex 版混装到同一共享技能目录。

## Codex 与 AGY 共享技能

[agent-collab](shared/skills/agent-collab/SKILL.md) 用本地 Git 仓库交接开发和 Code Review 任务。一个功能可以关联多个业务仓库，前后端分别接手、交叉评审，最后统一验收。交接后需要在另一端发起接手。

适用于同一台 Mac 或 Linux 机器上的本地会话，需要 Python 3.9+、Git 和已配置的 Git 提交身份。两端使用同一份技能。首次安装时，在本仓库根目录执行以下命令，已有的技能目录和协作仓库会保留。

```sh
(
  set -eu
  src=shared/skills/agent-collab
  dest="$HOME/.agents/skills/agent-collab"
  repo="$HOME/work/agent-workspace"
  mkdir -p "$HOME/.agents/skills" "$HOME/work"
  if [ ! -e "$dest" ]; then
    cp -R "$src" "$dest"
  fi
  if [ ! -e "$repo" ]; then
    cp -R "$src/assets/workspace" "$repo"
    git -C "$repo" init -b main
    git -C "$repo" add -- AGENTS.md TASK.md PLAN.md messages/.gitkeep attachments/.gitkeep
    git -C "$repo" commit -m "初始化本地协作模板"
  fi
  python3 "$dest/scripts/collab.py" list
)
```

新仓库还没有任务时，`list` 没有输出。已有协作仓库的用户可直接使用原有任务，不需要重新初始化。

- 在 AGY 中输入 `/agent-collab 创建协作任务，前端由 AGY 负责，后端交给 Codex。先约定接口，再分别开发。`
- 在 Codex 中输入 `$agent-collab 接手 <任务 ID> 的 backend，完成后交给 AGY 评审。`

用实际任务 ID 和仓库别名替换示例值。任务锁约束通过该技能操作的会话，独立工作目录不会自动隔离数据库等外部资源。
