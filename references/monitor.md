# 用官方后台复盘互动

这条流程只读账号。不要进入评论清单、发帖、点赞、关注、调整间隔或启动定时任务。收到账号日报、复盘几轮、查看串门效果、同行变化或朋友热帖的要求时，先限定账号、日期和轮次。读取具体页面须有相应的访问权限。只有汇总且不能落盘时，在对话里分析用户已给资料。所有原始数据、看板、快照和报告留在私人目录。

## 先认清数据

1. 在获准的 Computer Use 浏览器核对本人账号。打开 [X Analytics](https://x.com/i/account_analytics)，记录日期筛选、页面所示时区、当前粉丝和认证粉丝口径，分别导出 Overview 和 Content，保留每次取数时间及原始文件。日期沿用报表，未结束的最后一天标为部分。时间未标时区时不要猜。
2. 在 Content 分开查看 Posts 和 Replies。即使页面选了 Replies，导出也可能混入主帖。逐页去重核对帖子 ID、数量和展示合计，能核对时连同点赞、回复和转发一起核对。只填确实核对过的 ID。看不到完整列表时不要把剩余行都归给另一类。
3. 用本人回复链接末尾的 ID 关联所属轮次。用已有回执和账本核对父楼、对象和任务，保留未匹配项。选定重点轮次逐条打开本人链接，读取公开浏览，确认下级留言作者和直接父楼，只有对方接话才录入 response。缺失和零分别保留。公开读数与报表不合时列出两套时间与来源。
4. 要看同行时按获准名单取相同窗口的主页样本。只读数据，不点击互动。帖子要记录作者、原文 ID、发布时间、当时是否已关注、观察时间及准确浏览量。只有一次读数时只建基线，缺少授权或样本时留空。不要把网页缩写换算为精确值。
5. 用下面的 monitor 命令生成报告。返回账号日期、匹配覆盖、分轮与分类结果，分开讲曝光、对方回应和新增关注。列典型回执、差异、样本数与窗口，说明缺测、单个大值和重叠的影响。短期波动不能证明某种话术或版本更好。

## 运行

在技能目录可直接跑[虚构示例](../examples/monitor.json)。示例看板不会打开任何真实作者链接。命令只依赖 Python 3.10+ 标准库。

```shell
python -B scripts/garden.py monitor examples/monitor.json --page demo-view.html --snapshot demo-point.json --json demo-result.json
```

实际用法如下。把文件名换成私人目录中的新文件。第一次去掉 `--previous`。不读取已有账本时去掉 `--ledger`。不带三个输出选项时将报告写到标准输出。

```shell
python -B scripts/garden.py monitor ../private/input.json --ledger --previous ../private/previous.json --snapshot ../private/next.json --page ../private/view.html --json ../private/result.json
```

- `--ledger` 以只读模式打开同一账号的 garden.sqlite3，仅取截至取数时间已确认的评论回执。以 `match_dates` 限定日期，未出现在 CSV 的回执按发布 UTC 日期筛。按 ID 去重，手工轮次名优先，作者、类型、父楼冲突须查证。
- `--snapshot` 为累计快照。下次仅传最近一份完整快照即可保留先前取样，也可重复传入同账号的 `--previous` 合并分支。不能混用演示和真实数据。每次保留旧版本。相同字节的 CSV 改取数时间会被拦截。仅在核实是另一次独立导出且数据确实相同时，将 `reexport_verified` 置为 true。
- `--json` 是本次汇总，`--page` 是无外部依赖的本地交互看板。输入、原始导出与快照均含私人信息。只分享技能源码和虚构示例。打开看板离线可用，主动点击原文链接才会打开网站。监测按次计算，未配置常驻采集、通知或互动。

## 输入字典

UTF-8 JSON。所有 ID 用十进制字符串，所有时间须带时区，计数为整数。账号名不区分大小写。CSV 放在 JSON 同一目录，使用 UTF-8 英文表头。输入示例中的发布时刻和计数是虚构的。实际使用新建文件，不沿用演示 ID。

| 字段 | 用法 |
|---|---|
| account、as_of | 本人用户名及报告截止时间。demo 默认 false。 |
| audience | 可选官方页面粉丝快照，含取数时间 at、总粉丝 followers、认证粉丝 verified。认证粉丝占比仅在两项同一时刻有数且总粉丝大于零时计算。 |
| overview_csv、overview_at | [概览样例](../examples/monitor-overview.csv)和实际导出时间。latest_day_partial 默认 true。至少 Date、Impressions。概览 CSV 无账号列，须在网页核对账号。 |
| content_csv、observed_at | [内容样例](../examples/monitor-content.csv)和实际导出时间。至少 Post id、Post Link、Date、Impressions。按完整精度的 ID 关联，避免表格软件转换科学计数法。 |
| 两类报表选填列 | Likes、Engagements、Replies、Reposts、Profile visits、New follows、Bookmarks、Shares。概览另有 Unfollows、Create Post。缺列或空白按未知。 |
| match_dates、original_ids、reply_ids | 起止日期数组，格式 YYYY-MM-DD。后两项为本次内容 CSV 中已核实的主帖与回复 ID 数组。交集和重复 ID 都会被拦截。 |
| receipts、focus | 每条含 id、author、mode、session，建议附 target 父楼 ID。mode 为 replies、visits、follower_posts 或 discover_posts。focus 为重点 session 名称数组。 |
| public | 公开复核数组，每次提供本人回执 id、at、views。可附 likes、replies、原作者直接回帖 ID response。仅有取数区间时用 since 记录区间起点，at 记录终点。保留最早与最新浏览。 |
| incoming | 收到的可验证留言，含 id、author、at。和回评父楼及 response 按 ID 去重。仅靠计数不猜作者。 |
| peers | 同行数组，含 author、at、followers，可带同范围 posts 和 impressions。UTC 每日取最后一条，相隔多日只报区间差。 |
| watch | 同一原帖多次观察，含 id、author、published、at、following 布尔值、views。views 必须是同口径累计数。 |
| visit_attribution | 日期到已证实源于主页访问的新增关注数的映射。默认缺失。仅在同日主页访问、新关注及完整性状态保持一致时衔接上次的同口径证据。 |
| settings | 可调正整数 quiet_days 默认 7，views_per_hour 默认 1000，min_minutes 默认 10，fresh_minutes 默认 120。只影响本报告，账号发送间隔另行设置。 |

## 七类指标的解释

1. **账号日报**以官方日期列出曝光、互动率、访问、新增、取关、净增。互动率为互动次数除以展示次数。内容 CSV 的单帖累计与概览时段分开，不强行对齐。
2. **回执追踪**从 [X 帖子 ID](https://docs.x.com/fundamentals/x-ids) 的 Snowflake 时间起算。发布后 1、24、72 小时分别向后容许 5、30、60 分钟，选窗口内第一次真实的官方读数。仅当次内容 CSV 用于本期汇总。历史快照用于逐条窗口、往来和趋势。pending 记录待观察时间。错过的窗口留空，不能把当前数回填为过去的数。
3. **好友串门榜**只统计 visits，按曝光中位数排序。列次数、访问、获回复、对方接话和新增关注。新粉回访及陌生人发现单列。
4. **同行变化**同时呈现粉丝变化、发帖量、曝光和 watch 中的具体帖子表现。公开浏览不等同于本人后台展示。
5. **好友热帖**按最新浏览减最近一个相隔足够久的有效读数，再除以间隔小时。仅在已关注、两次读数间距和最近读数年龄均不超新鲜度、增速达到阈值时提示。孤立、回落、过旧或未关注的记录不触发。
6. **关系图**按证据统计发出、收到、当日双向、跨日双向和久未联系。跨日至少两个 UTC 日且两个方向均有记录。名称可能变更，单向表示目前证据只覆盖一个方向。
7. **转化**逐帖每千曝光新增关注为同条同窗有归属且曝光大于零的关注合计除以对应曝光合计再乘 1000。日报用账号新增与展示计算强度。主页转化率仅用已证实来自主页的关注除以同日访问。分母为零或证据缺失返回 null。不同层级不能相加，记录不证明因果。

已有统一帖龄数据也可以继续使用[简版流量复盘](metrics.md)。可选离线界面检查需要本机已有 Node.js、Playwright 和 Chromium。在上面生成示例后执行 `node tests/test_monitor.cjs demo-view.html`，需要时设置 CHROME 为本机浏览器可执行文件。
