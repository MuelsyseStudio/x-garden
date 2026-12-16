# 评论区防漏查

在 Skill 根目录离线跑一次[演示快照](../examples/inbox.json)。同一留言在提及与最新回复中各出现一次，轮末又查到另一条已回。结果应有 1 条可拟稿、1 条待核，折叠区仍有 2 项未展开。

```powershell
python scripts/garden.py plan examples/inbox.json
python scripts/garden.py inbox garden_demo --demo
```

## 采集一轮

先用 `python scripts/garden.py inbox myname` 看上次 `coverage.pending_sources` 和 `pending`，把未查完的主帖、留言 ID 带到本轮。仅在本轮授权范围内打开原楼，不沿用上一轮的发送权限。用 Computer Use 核对当前账号、主帖作者和时间范围。按下列顺序逐项记录，未打开的来源留空缺，打不开或达到上限就标为未完成。

| source | 应检查的网页 | 要记录的内容 |
|---|---|---|
| `profile` | 个人主页的近期本人主帖和置顶帖，排除转帖和别人的主帖 | `roots` 填本轮本人主帖 ID 数组。置顶单列 `pinned_id`，已核实无置顶填 `null`，未检查则省略 |
| `mentions` | 通知中的提及 | 点击通知到原楼确认。只见提及页永远会提示缺口 |
| `recent` | 逐帖打开最新回复，检查首页排序可能漏掉的留言 | 每帖单列一条来源，写 `root_id` |
| `nested` | 同一主帖下逐条展开更多回复、直接父楼和后续讨论 | 每帖写 `root_id`，核对目标留言下是否已有本人直接回复 |
| `collapsed` | 每帖可见的折叠区、更多回复入口 | 每帖写 `root_id`，记录未展开数量，不尝试访问不可见内容 |
| `recheck` | 轮末刷新提及，回到活跃主帖的最新回复，复核新增、冲突和已回项 | 放入新增或重新核实的完整留言。已回项可只填 `answered_ids` |

一个快照的顶层填 `account`、`mode="replies"`、`as_of`、`sources` 数组。只用模拟数据时设 `demo=true`。每一项填 `source`、`items` 和 `complete`。无留言时用空数组。来源可以另填带时区的 `as_of`，省略时沿用外层时间。轮末补查的时间应至少与本轮最新来源一样晚。若提供 `account_id`，各处必须一致。所有 ID 都用十进制数字字符串。

只有在本轮范围内查完这一来源时才写 `complete=true`。未查完写 `complete=false`，`remaining` 填已知未展开项数，未知可省略。避免跨来源重复计算同一入口。网页显示的总回复数可能包含楼中楼、本人回复等，不能直接据此推断漏掉多少条。

留言沿用[回评快照](../examples/replies.json)的字段。区分目标留言 `id`、直接父楼 `parent_id` 和本人主帖 `root_id`，保留必要上下文。未核实本人是否已回填 `replied=null`。网页上找不到数字 `user_id` 可省略，禁止把留言 ID 当作用户 ID。

## 合并和续查

```powershell
python scripts/garden.py plan "$HOME/x-mentions.json" "$HOME/x-threads.json"
python scripts/garden.py inbox myname
```

- 可把多份普通回评快照或含 `sources` 的快照一起给 `plan`。回评按留言 ID 去重，串门、回访分别处理。旧快照没有来源标记时照常筛选，并提示覆盖未知。[只读 API](reader.md) 仅提供提及页和已回证据，不会自动展开网页。
- 原轮次仍有效时用 `plan 补查.json --join SESSION` 补录。较新的折叠区检查可以清掉该帖之前的未展开项，最后一份 `sources[].coverage` 汇总本轮来源。只补录结果时无需再加授权。独立新轮次只继承未结缺口，需要重新检查本轮范围。
- 串门和回访也会在去重前比对同一目标的新证据。同一时间的快照有冲突，或最新快照显示本人已回、对方谢绝、关系或正文变化时，旧候选停止交接。回原楼重新核对。
- 同一留言仅在作者、正文、主帖及父楼语境一致时补齐唯一的数字用户 ID。本人已回、对方谢绝互动优先。只要有待核证据就不放行。冲突需回原楼重新确认，在后续时间更新、标明完成的 `recheck` 中录入该条完整证据。已回证据仍然有效。旧轮次在交接前也会复查。
- `sources[].coverage` 列出本轮查看过的来源 `checked`、逐项记录 `checks`、已知未展开数 `unexpanded`、重复数 `duplicates`、冲突 ID `conflicts` 和缺口 `gaps`。数量未知的缺口仍需处理，即使 `unexpanded` 是 0。`visible_checked` 仅表示本轮指定的可见来源均报告完成，无法证明平台上的全部留言已查完。
- `inbox` 显示最新检查点和未处理 ID，部分来源不能清掉别处的未结项。已保留或确认的动作、最新排除名单、暂缓中和不再推荐的目标会从 `pending` 隐去。`open` 只供回原楼复核，`review` 和 `conflict` 需先查明原因。待补清单不会自动进入发送队列。清单按账号和演示环境隔离，仅保存检查元数据、ID 和摘要哈希。快照和本地审阅轮次另含正文，请妥善保管。
