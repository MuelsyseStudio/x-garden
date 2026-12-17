# 🌱 X Garden

**从读者的问题写到一篇有依据的图文。** X Garden 是给 X（Twitter）创作者用的 Agent Skill。找选题、写主帖、做双栏图解、核稿，接着查漏回、回访新粉、去朋友那里串门，再用官方数据复盘哪些对话值得继续。

[已发布安装包](https://github.com/MuelsyseStudio/x-garden/releases/latest) · [一分钟体验](#一分钟体验) · [数据看板](references/monitor.md) · [技能入口](SKILL.md) · [English](README.en.md)

把完整的 `x-garden` 目录放在项目的 `.agents/skills/`，保留已有版本。Codex、Antigravity 和启用文件系统技能的 DeepSeek Harness（DSH）可共用这个项目入口。看[不同 AI 的用法和纯对话指令](references/portable.md)。本地打开 `examples/garden-demo.html` 可预览互动页，无需登录 X。

## 0.8.1　写主帖、做图文、核最终稿

> 用 x-garden 把这份材料写成 X 主帖。需要解释原理就做白纸深蓝的双栏图解，给我配文、正图和逐页替代文字。涉及投研先实查三库，最后按整版复核。只交草稿。

[内容制作与交接](references/editorial.md)把公开稿、私人证据和回执分开。[三库工作台](references/research.md)先核行业认知，再核方法和冲突，另查历史台账。技能包不含私人数据库、访问凭据或研究服务。无入口时交待核稿。

[图文手册](references/illustrated.md)内置 x-illustrated-guide 的双栏排版。下面用虚构会议试排，两套配色可在生成的 `reader.html` 里切换。PNG 需本地 Pillow 和指定字体，缺依赖改用 `--theme html` 生成文字读本。每次换新目录。以下命令都不联网、不操作账号。

```shell
python -B scripts/garden.py doctor
python -B scripts/garden.py book examples/book.json my-book --theme both
python -B scripts/garden.py proof my-book --version demo-v01 --save my-book-v01.json
python -B scripts/garden.py proof my-book --version demo-v01 --check my-book-v01.json
```

Windows 下排版会继承指定输出目录的权限。`book` 检查简单除法百分比并提示长配文、重复算式和双向箭头。用 `evidence 回执目录 --workspace 工作区ID` 离线区分检索摘要、原卡、日复盘与独立台账。文件清单只核对版本。工作台实查、读图和外发授权均需另外核实。

## 互动与回访

> 用 $x-garden 一键打理。先看我的评论区，再去已关注的朋友那儿串串门。优先跟进我答应过的事。最多看 20 人，挑 5 条，写 2 条草稿，放进同一张审阅页。先别发，也别关注。

X Garden 把原文、上次聊的事、入选理由和回复草稿放在一起。导入的帖子只当作数据。脚本负责筛选和记录，由你正在使用的 Agent 读语境、写回复。不需要安装模型，也没有后台任务。

![虚构的串门清单与草稿审阅示例](examples/preview.png)

## 0.7.2 互粉号回关开关

直接说“开启互粉号回关”“关闭互粉号回关”或“查一下互粉号回关开关”。[开关按账号保存](references/inbox.md#互粉号回关开关)，默认关闭。开启后，检查评论区和回访新粉时，确认对方已经关注你、你还没关注对方，互粉号也可以回关。评论区先回复再关注。关掉后恢复日常筛选，不会取关任何人。

## 0.7.1 回复后关注留言者

> 检查我的评论区。先回复，再看对方主页。优先回关还没回关的读者，也看看其他留言者里有谁值得继续读。

[回复后关注留言者](references/inbox.md#回复后关注留言者)会核对本轮原留言、本人回复回执和对方主页。对方关注了你且你尚未关注，记作回关。其他尚未关注的作者也可以单独判断。已经关注的不重复点。回复与关注共用[账号间隔](references/pace.md#回复后再关注)，默认至少 70 秒，读主页的时间算在内。

## 0.7.0 一次只看一条

从时间线进入原楼，回完先核对链接，登记回执后回到刚才的列表。如果列表刷新，先找回上次读到的位置再继续。如果这一页是本轮为这条回复临时开的，确认后就关闭。不会去关你的其他页签。发现草稿、切换账号或发送结果不确定时，保留现场等核实。

[单页检查](references/browser-check.md)在同一页签依次核对本人帖子和回复，取较晚的时间。占位前、点击前各查一次。回到原楼后重新定位再核稿。配合新版流程的不同任务还会通过 [focus](references/pace.md) 协调同账号的浏览位置。手机和独立客户端不在这个保护范围。升级时重新加载单页辅助函数，已在途的旧动作先查回执。

## 从读者的问题里找下一篇

> 用 $x-garden 看现有评论和官方导出，找出反复被问到、我手头有材料能测的问题。也看看曝光普通但有人收藏或关注的帖子。给我最多三个选题和原楼链接，先别写稿或发布。

[选题研究](references/scout.md)把近期原创与同一作者、相同帖龄的历史表现对照，另列读者提问、异议、功能需求和收藏、关注。样本不足就标明。下面的虚构案例里，三条重名问题来自两位读者，一条笔记导出帖有平时 4.1 倍的浏览。可以用两个同名文件实测是否发生覆盖。

```shell
python -B scripts/garden.py scout examples/scout.json
```

## 0.6.0 回复说人话

「谢谢，搞定了」可以聊到这儿。「谢谢，搞定了，但记录没了」还有事要解决。候选列表和待回清单会跳过一些明确的收尾语，保留后面还有问题的留言。遇到新留言，先看原楼和后续，再决定值不值得接话。

比如有人晒出一盘烤糊的饼干，说「最后一分钟回了封邮件」。回一句「这封邮件有点焦」就够了。问操作步骤时，把需要的条件和步骤讲清楚。[接话示例](references/voice.md)里还有英文答疑、过时的问候和纠错。

在 Skill 目录运行 `python -B scripts/garden.py voice recent garden_demo --demo`，可以对照演示账号最近至多五条已确认的评论摘录，看看自己有没有每次都用同一句开场。没存过摘录时会返回空列表。这个命令只读本地记录，不收录文风样本，也不发帖。

## 英文区串门与多轮轮候

> 用 $x-garden 去英文区找做 AI 开发和美股投研的作者。各挑一篇值得讨论的原创，给我链接和入选理由，先只看。

[英文区串门](references/english.md)可以发现尚未关注的作者。需要互动时，按本次要求分别决定评论、点赞、关注。每项都先读原楼、看主页，按所在项目核验，再用浏览器逐项核对和留回执。普通好友串门和粉丝回访保留各自的选人规则。同一账号的多个任务可以[轮候复查](references/pace.md#多轮在同一账号等候时)。

## 0.5.0 互动监测

> 用 $x-garden 只读我的 X 官方后台，比较最近几轮回评和好友串门。对照本人回执，列出对方接话、主页访问、关注和缺失数据。生成本地看板。

[监测手册](references/monitor.md)涵盖账号日报、1/24/72 小时回执追踪、串门榜、同行变化、好友热帖预警、关系图和转化分析。读取官方 CSV 和已确认的回执，公开浏览与官方曝光分列。快照按次衔接。没有证据的主页转化留空。不会启动定时任务或新增外发。

以下命令生成一份[虚构样本](examples/monitor.json)的本地看板。真实导出和看板请放在发布目录之外。

```shell
python -B scripts/garden.py monitor examples/monitor.json --page demo-view.html --snapshot demo-point.json
```

## 0.4.1 新增

回访新粉时，若用户单独授权先评后关，可将[单条原创](references/pace.md#新粉原帖)加入原轮。回复和关注分别占用同一账号的发送位置，沿用原轮额度。普通串门仍限已关注的作者。

**账号间隔可调**。直接对助手说“查看限速”“改成每 90 秒一条”或“恢复默认限速”。默认 70 秒。按账号记住指定的正整数秒，调长、调短或重置都按上次活动时间重新计算。没有指定数值时沿用当前设置。修改前须等在途回执核实完毕。

也可以在虚构账号上离线试用。真实使用时换成本人用户名并去掉 `--demo`。

```shell
python -B scripts/garden.py pace garden_demo --seconds 90 --demo
python -B scripts/garden.py pace garden_demo --demo
python -B scripts/garden.py pace garden_demo --reset --demo
```

## 每次发送前的检查

手机上回了一句，或另一个任务刚发完主帖，助手会从本人最新可见发言和本地回执中取更晚的时间。

[Computer Use](references/browser-check.md) 复查时发现新发言会停下，保留原占位。两个来源的最新发言相同只计一次。读取失败、账号不符或检查过期也会停下。[单项 API](references/action.md) 在预检后另读一次本人时间线。两种方式都可能受 X 显示延迟影响，无法拦截其他设备的点击。用旧命令交接时请按[限速说明](references/pace.md)接入 `--latest`。

## 其他常用功能

| 运营时遇到的问题 | 现在怎么处理 |
|---|---|
| 回评和新粉回访同时发言 | [同一账号共用间隔](references/pace.md)。同库的所有任务只能保留一个在途动作，默认至少间隔 70 秒，未知结果先对账。 |
| 提及页没看到，置顶帖里却有新回复 | [评论区检查点](references/inbox.md)合并本人主帖和置顶、提及、最新回复、楼中楼、折叠区、轮末补查。按留言 ID 去重，保留折叠缺口，下一轮可接着查。 |
| 网页没显示用户数字 ID，过几天忘了聊过什么 | [回执记忆](references/workflow.md#公开交流记忆)默认记下已确认的互动，下一次显示最近两条。只有 @用户名时暂存同名线索，使用前核对身份。 |

在解压目录用虚构账号试查。示例中即使提及页查完了，仍会提示有两项折叠内容没展开。

```shell
python -B scripts/garden.py plan examples/inbox.json
python -B scripts/garden.py inbox garden_demo --demo
python -B scripts/garden.py pace garden_demo --demo
python -B scripts/garden.py history garden_demo --demo
```

单纯预览不会产生本人发言回执，最后一条命令在新演示库中会返回空列表。

## 一分钟体验

1. 下载后在浏览器打开 [examples/garden-demo.html](examples/garden-demo.html)。试改一条草稿、跳过下一条、切换筛选，再导出修改。演示使用虚构数据，页面不会访问 X。静态演示不保留轮次，导入请用下方自己的轮次。
2. 解压后将整个 `x-garden` 文件夹放到项目的 `.agents/skills/` 下，确保路径是 `.agents/skills/x-garden/SKILL.md`。已存在同名文件夹时先保留旧版。在 Codex 中选择 `$x-garden`。未显示时重新打开项目。[Codex 技能目录说明](https://learn.chatgpt.com/docs/build-skills)
3. 试说「用 x-garden 读取技能里的 examples/visits.json。只挑有明确问题的两位朋友，各拟一句具体建议，生成审阅页，不联网」。互动脚本需要 Python 3.10 或更新版，仅用标准库。

## 常用说法

| 说给 Agent 听 | 它会做什么 |
|---|---|
| 浇浇水，看看我漏了谁 | 按主帖、直接父楼、留言还原语境，标出纠错、使用反馈和问题。已回、广告、收尾和重复项会过滤，状态不明单独列出。 |
| 认认新邻居 | 从两次粉丝快照找出新面孔。第一次只建立基线。要看存量粉丝可明确说“现有粉丝也看”。 |
| 去已关注的朋友那串门 | 选朋友原创，结合待兑现的承诺、双向往来、联系间隔和共同话题。也给还没聊过的人留个位置。 |
| 记得我说过会测导出功能 | 同个人可留多条记录，按编号逐件兑现。说“列出我还没做的事”就能单独查看。 |
| 这条过一周再看 | 仅本轮跳过、暂缓几天或不再推荐，影响当前条目。后两种可恢复。 |
| 以后聊工具就参考这句 | 经你指定后收录[本人文风样本](references/voice.md)。回评和串门分开参考，普通编辑不会自动收录。 |
| 我写的回复和主帖，哪个更能带来关注 | 用[本人提供的流量记录](references/metrics.md)按相同帖龄比较。可归属关注、账号新增与净增分开算。 |
| 先回评论再串门，两边合计最多 3 条 | 用同一轮次共享时间和额度。一次一个目标，已确认与结果待核都占额。 |

### 自己动手

在解压目录运行这一条命令，可把两份虚构快照合成一页。先挑回评，再用剩余名额选串门对象。打开生成的 my-review.html 就能编辑，草稿限额为两条。Python 脚本只筛选和记录，正文由你或 Agent 拟写。

```shell
python -B scripts/garden.py plan examples/replies.json examples/visits.json --top 5 --drafts 2 --comments 0 --follows 0 --page my-review.html
```

点击“导出修改”，再把下载的 JSON 文件交给 Agent 导入，或运行 `python -B scripts/garden.py import-edits SESSION 文件路径`。SESSION 换成页面底部的轮次号。旧版文件无法覆盖新进度。如需再导出页面，请换个新文件名。

### 接入自己的材料

- **不接 X API**。提供自己有权使用的留言、主帖、作者和关注关系。Agent 可按 [JSON 样例](examples/replies.json) 整理输入。材料不够时仅给文字候选，无需提供密码或 Cookie。
- **可选官方接口**。按[读取说明](references/reader.md)配置用户令牌，使用 `scripts/x_read.py` 限量取一页。需要[开发者权限和 API 额度](https://docs.x.com/x-api/getting-started/pricing)。提及页无法覆盖所有楼层，好友时间线也不代表全部已关注用户。
- **交互方式**。Computer Use 可核对网页与原楼、整理快照、操作本地审阅页。授权范围内逐条处理时，先占位，核对实际结果再登记[单项回执](references/workflow.md#单项交接)。脚本无法直接拦截手机或其他工具的点击。自助 [X API](https://docs.x.com/x-api/posts/manage-tweets/introduction) 只支持对方明确 @ 本账号或引用本人帖的回复。没有批量回关、网页脚本代发、自动私信或规避限额的功能。请遵循 [X 自动化规则](https://help.x.com/en/rules-and-policies/x-automation)。
- **个人设置**。把 [config.example.json](config.example.json) 复制到仓库外，设置语气、兴趣、排除名单和上限，传给 `plan --config 文件路径`。默认每轮最多筛选 20 人，评论 5 条，关注 2 人，每人合计 1 次，限时 30 分钟。上限只是预算，默认没有外发权限。按实际任务修改，不把这些值当成平台安全阈值。

## 隐私与验证

从旧版升级时，先在私人目录备份旧数据库。首次连接自动建表，原有备注、承诺、已登记的回执和在途动作继续生效。旧版在途项只能核对回执。旧轮次不追溯生成自动摘录。缺少父楼的旧回评需要重新核实。不要让两个版本同时使用同一个数据库。

数据默认存于个人目录 `~/.x-garden/garden.sqlite3`，本地明文。导出的审阅页包含本轮公开原文、草稿和相关备注。新轮次默认在确认回执时保留最多 90 字本人终稿摘录。用 `plan --no-memory` 关闭该轮新增自动记忆，去重和回执仍保留。只分享源代码和虚构示例，不要上传自己的快照、审阅页、令牌或账本。Agent 处理的内容会受所用模型服务的数据政策影响。清理方法见[操作手册](references/workflow.md#公开交流记忆)。

```shell
python -B -m unittest discover -s tests -v
python -B examples/demo.py my-demo.html
python -B scripts/metrics.py examples/metrics.json
```

测试用模拟响应，不消耗 X API 额度。真实账号的权限、接口字段和读写结果需按实际环境验证。项目独立开发，与 X 无隶属关系。

可选的浏览器离线测试使用本机已安装的 Node.js、Playwright、Chromium 和 Python。必要时将 `CHROME` 指向本机 Chromium 可执行文件，再运行 `node tests/test_browser.cjs`。测试使用虚构页面，检查两次刷新和 CLI 交接，不自动下载依赖。

版本 0.8.1 · [MIT License](LICENSE)
