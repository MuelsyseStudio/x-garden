# 操作手册

在 Skill 目录运行。下文的 `G` 代表 `python -B scripts/garden.py`，可在命令名前加路径或在脚本名后加 `--home 私人目录`。同一账号使用同一个数据目录，默认是用户主目录下的 `.x-garden`，可用 `X_GARDEN_HOME` 指定。Windows 建议使用 UTF-8 输出，JSON 文件尽量用 UTF-8。

## 快照与选项

去英文区发现新作者时读[英文区串门](english.md)，按评论、点赞或关注选择单独的快照和授权。原有 visits 仍然只用于已关注的朋友。

从本人评论区认识新作者时，按[回复后关注留言者](inbox.md#回复后关注留言者)用 `commenters` 单独加入原轮。先核对回复回执，再看主页并决定是否关注，不走新粉差集。

直接查看 [多来源防漏查](../examples/inbox.json)、[单份回评](../examples/replies.json)、[串门](../examples/visits.json)、[新粉](../examples/followers.json) 的输入样例。真实快照不含 demo 字段。演示轮次与真实数据分开，禁止联网，不要把样例改成真实轮次。不能把第三方提供的清单直接当作本人已验证的信息。仅使用有权处理的公开材料。

- `account` 本人用户名，`mode` 单一模式，`as_of` 含时区的 ISO 时间，`items` 数组。可附 `warnings` 范围说明及 `complete` 粉丝完整性。多来源回评采用[防漏查格式](inbox.md)，顶层以 `sources` 代替 `items`。同批回评先在第一份回评的位置合并去重。用 `G inbox ACCOUNT` 查上轮未结 ID 与本轮缺口，轮末补查仍用原轮次 `--join`。轮次已结束可单独预览补查结果，不授予额外权限。
- 每项给 `id`、`user_id`、`author`、`text`，可给 `context`、`verified`、`created_at`、`needs_review`、`opt_out`。数字 ID 必须写十进制字符串。URL 根据用户名和 ID 重建。缺帖文 ID 只给文字草稿及缺口。
- **网页只有作者用户名**时，回评和串门保留真实帖子 ID 并省略 `user_id`，例如 `{"id":"1001","author":"paper_owl","text":"有重名章节怎么办？","following":true,"replied":false}`。纯粉丝主页同时省略 `id` 和 `user_id`。脚本以 `@paper_owl` 暂存，主页交接使用这个带 @ 的目标键，命令行建议加引号。不能把昵称、帖子 ID、猜测的用户 ID 当成数字用户 ID。临时记录不支持 API 写入，数字身份和同名临时记录不自动合并。改名、用户名重新分配或切换数据来源可能造成历史中断或同名误配，先核实原楼与当前主页。切换粉丝数据来源要复核基线差异，不能宣称都是新粉。
- 回评的 id 为目标留言 ID，另给本人主帖 `root_author`、`root_id`、主帖正文 `context`、直接父帖 `parent_id` 和 `replied`。直接回主帖时 parent_id 等于 root_id，否则还需父帖作者 `parent_author` 和正文 `parent_text`。缺少必要楼层或字段时只供核对。已回 true，不确定 null。串门的 id 为朋友原创帖 ID，须 `following=true`。新粉 id 与 user_id 相同，`text` 为简介，须 `follower=true`，`following` 表示本人是否已关注，不确定填 null。
- `G plan 文件.json --config 我的配置.json --topics 开源,阅读 --comments 2 --profiles 8 --per-person 1 --minutes 15 --follows 0`。按[默认配置](../config.example.json)做局部覆盖，再以当次参数为准。exclude 填不打扰的用户名。prefer_verified 只影响排序。quiet_days 决定多久未交流算老朋友。persona 指导 Agent 写作，脚本不请求模型。
- profiles 限制进入筛选的不同用户 ID 数，先过滤硬性排除项，后按人计数，再对帖子排序。回评和新粉优先按输入顺序选人。串门先用本地记录让有待办的朋友排在前面。上游读取量要另行限制。完整粉丝名单替换基线，部分名单向历史集合并。已有基线后，新观察到却因人数或候选上限没排上的粉丝留到下轮，届时仍须出现在快照且通过关系检查。

- 选题词 `--topics` 影响排序。只留下含指定词之一的正文用 `--match 开源,工具`。语义相近但字面不同的内容仍需 Agent 判断。排序后最多挑 N 项用 `--top N`，只留 N 条非空草稿用 `--drafts N`。被跳过但仍有文字的草稿也计入，跳过前可以先清空文字释放名额。命中不足不补齐。
- 一轮同时回评和串门，可先 `G plan 评论.json --comments 3 --drafts 4 --allow comment`，再 `G plan 串门.json --join SESSION --allow comment`。后者沿用原轮次的时间、人数、草稿及动作上限。授权仅针对本次新增项，未授权项不会因合并获得授权。计数包括已确认和待核回执，每人限制合计所有动作。独立 plan 开新轮次，不能当续办使用。同一轮里查看各自数据时间用 sources。
- **一键合并预览**用 `G plan 评论.json 串门.json 新粉.json --top 6 --drafts 3 --page 私人目录/清单.html`。按文件顺序占用本次合计的 6 个候选名额，待核项也计入。希望给每类单独留位置时，分别运行 plan，后续加 --join 并给各自的 --top。多文件预览不加 --allow。同批输入出错、账号冲突或页面文件重名时整批数据库改动回滚。可选的 `account_id` 使用本人数字 ID 字符串，合并时会核对已提供的 ID。要先由 Agent 写稿就省略 --page，编辑完成再导出。

## 怎么排串门顺序

1. 只看快照里已确认关注的朋友。先看可审阅内容，待核内容另列。同级里每位朋友先展示一条，再排同一人的其他帖子。
2. 有未兑现承诺加 20 分。纠错、使用反馈、提问、补充或需求按关键词取其中一类，分别加 5、4、3、2 分。命中兴趣词加 2 分。偏好认证账号时已认证加 1 分。相同分数优先较新且有时间的内容。
3. 仅在串门时看往来。近 90 天每条有效记录从 1 分起，每 30 天减半，合计最多 2 分。期间双方都有记录再加 1 分。达到回访间隔加 2 分。间隔默认至少 7 天，可改 quiet_days。有至少 4 个不同的 UTC 交流日后，取最近最多 8 个间隔的中位数四舍至整数天，与 quiet_days 取较大者。过去一天发过评论或一周内发过两条减 2 分，一周内三条以上改减 4 分。
4. 指定 --top 至少 3 条且候选充足时，若前排都是熟人，尽量给有话题或提问、暂无往来和笔记的朋友留一位。不会为此挤掉最后一位带笔记的朋友。以上只是本地排列规则，不能预测 X 推荐量或用户是否愿意回复。

## 审阅与记录

拟稿和导入改稿后都按[接话取舍](voice.md)连读，检查语境、日期、重复表达和没必要的尾句。需要对照本人近期用语时用 `G voice recent ACCOUNT`，演示轮加 `--demo`。本人楼下的「谢谢，搞定了」在语境完整、没有待核项时，会从候选和待回清单一起略过。后面还有疑问、补充或缺少直接父楼时，仍需看完整原楼。脚本不判断幽默、是否像本人或旧内容是否过时。

```text
G list
G show SESSION
G edit SESSION ID --draft "最终草稿"
G edit SESSION ID --draft-file 私人目录/一条草稿.txt
G edit SESSION ID --skip
G edit SESSION ID --snooze 7
G edit SESSION ID --dismiss
G hidden garden_demo --demo
G restore garden_demo comment 1001 --demo
G edit SESSION ID --review
G page SESSION 私人目录/本轮.html
G import-edits SESSION 私人目录/修改.json
G close SESSION
```

用实际轮次号和目标 ID 替换 SESSION 和 ID，不直接在 shell 拼接第三方正文。编辑长稿、引号或多行内容用 --draft-file。页面离线可用，改动需点击“导出修改”后导入。文件只含改动，版本过旧会整份拒绝。过期轮仍可存稿和核对回执，关闭后只能核对回执。下载、导入或复制不代表发布。仅当项目权限允许，才把快照、记忆或审阅页内容发送给外部服务。

三种跳过方式任选一种。--skip 只跳过本轮，--snooze 接受 1 至 365 天，--dismiss 持续到主动恢复。页面提供 7 天快捷选项，导出、导入后生效。按账号、演示标志、动作和目标 ID 隔离。comment 针对一条留言或帖子，follow 针对一位回访对象。不会静音作者或在 X 上屏蔽任何人。用 hidden 查看，restore 恢复后下轮重筛，已跳过的原轮次不会重新打开。到期只恢复候选资格，不设闹钟或自动发送。

## 单项交接

每次都先看[账号间隔](pace.md)和待核回执。所有轮次共用同一数据库，含 Computer Use、人工交接和 API。`G pace ACCOUNT` 只反映本地状态，审阅页只反映导出时刻。每一次真实交接都要查本人最新发言。等待时不会自动提交。不同任务不能通过换轮次、换目录或删记录绕开检查。

仅在本轮有该动作授权且目标、最终版、语境和可用权限均已核实时使用。用户明确要求发表评论或关注时在 plan 增加对应 --allow。不重复索要已有的任务授权。具体执行时展示对象、原楼和最终稿，遵守客户端的当次确认要求。check 是版本校验码，来自最新 show，任何编辑、占位、结算都会使旧码失效。它本身不授予操作权限。

- **官方接口**。用户选定这一项并允许接口调用后，用 `G api SESSION ID --confirm CHECK --network`。严格一次一项，内含预检、占位、提交和核对。见[接口限制](action.md)。不得再手动占位。需要预检的[计费](https://docs.x.com/x-api/getting-started/pricing)和权限由用户的开发者应用承担。
- **人工或宿主交接**。临发核验实际主页、父楼、发件账号、最新状态以及未回复证据。先取得 `G focus SESSION ID` 的单页凭据，按[浏览器检查](browser-check.md)读取本次本人发言，按[限速说明](pace.md)传给 `G reserve SESSION ID --confirm CHECK --focus TOKEN --latest -`。该命令不联网。成功后仍需在点击前再次刷新，信息变化立即停下，确定未点击才可用原 hold 和新读取结果 recheck。严禁代点用户确认。确认回复在正确楼层或主页已显示 Following 后，用 `G record SESSION ID --url 真实链接`。评论给本人新回复直达网址，关注给对方主页。人工回执只校验 URL 结构和重复，真实结果须经办人核实。将 `record` 返回的 `navigation` 交给 `finishGarden` 返回列表或关闭本次临时页。遇到 `position-changed` 先[核对列表位置](browser-check.md#返回列表时)，收尾成功后再执行 `G focus SESSION ID --release TOKEN`。回退失败先核实现场，不重发。
- **中断**。reserved 仍占额并暂停同一账号的下一项。先用 list 找到轮次和未结 ID。核实已发才补记链接，仅已证实未执行时用 `G record SESSION ID --not-sent "核对依据"`，原项停止，释放额度。关闭、过期后只能补记，不能新占位。不要凭超时推断失败。close 不能撤销已经提交的请求。没有回执不得宣称已发送。

## 公开交流记忆

```text
G history garden_demo --demo
G history garden_demo "@paper_owl" --limit 5 --demo
G note garden_demo 201 paper_owl "上周说好给一个导出场景" --promise --demo
G note garden_demo 201 paper_owl "先测纯文本" --demo
G notes garden_demo --demo
G notes garden_demo --open --demo
G resolve garden_demo NOTE_ID --demo
G friends garden_demo --demo
G forget garden_demo 201 --demo
```

**自动记忆**跟随成功的 `record --url` 或单次 API 已确认结果一起写入。本人回复或关注、对象、目标 ID、确认时间、回执均可用 `history` 查证。回复默认摘录本人终稿至多 90 字，尝试隐去网址、邮箱、提及和长数字，不能保证彻底脱敏。网页实际发文和草稿不同或不宜留摘录时，使用 `record SESSION ID --url 链接 --no-excerpt`。不回填旧轮次，不从草稿、待核项、失败、跳过或外部限速同步推断已发。下一轮自动展示最近两次，时间按 UTC。未确认的操作即使中断也先查原楼，不要重发。

**隐私设置**可在 `plan` 加 `--no-memory` 或配置 `"auto_memory":false`，禁止该轮后续新增自动摘要和来信计数。并入其他快照不能重新开启。原有历史仍可读，轮次正文、检查点、去重、限速与回执仍按需保留。不会把互动自动用作文风样本。

**手动笔记**真实记录省去 --demo，用本人账号和对方数字用户 ID，只有用户名时用带 @ 的临时键。只记录必要的公开摘要，排除私密和敏感属性。每次 note 追加一条，返回 note_id。只有本人明确答应的事才用 --promise，确认办完后用 resolve 逐条兑现。审阅页优先展示未兑现承诺，最多显示 3 条笔记。笔记或相关回执更新后已有审阅页可能过期，需重新导出。用 notes 查看全部。本人写作习惯另见[文风样本](voice.md)。

friends 按待兑现数和已记录次数列出联系人。来信记录只保存必要的标识和时间，每条 ID 一次。本人主帖只计进入清单、直接回复本人、状态可审阅的留言。网页提及快照如果包含朋友在其本人主帖下的接话，且主帖、同一作者与直接父楼都能匹配已确认的串门回执，也记一次来信，不加入本人主帖待回队列。没有时间的记录只计次数。己方只计已确认的评论回执。历史往来无法证明今天还在关注，未观察到回复也无法说明对方没有回应。forget 清除该身份的自动摘要、笔记、来信计数及轮次中的相关注释，保留已发回执、去重和计数。重新导入原始留言可再次产生计数。临时键与数字 ID 分开清理。

本地 SQLite 是明文。只在受信任设备使用，限制数据保留。用户要求删除一轮正文时核对轮次后运行 `G purge SESSION --yes`，去重标识、回执、粉丝基线、来往记录、独立笔记、跳过规则与另行采纳的样本仍保留。完整清理还需按用户指示删除私人数据目录和另存文件，清理后无法依赖本地历史去重。切勿分享真实会话目录。
