# 单条回复或关注

仅在用户明确选定**这一个对象、这一次动作和当前版本正文**后使用。浏览审阅页、勾选候选、导入草稿和设定上限都不会发出请求。没有明确的单项操作时保留候选。公开互动仍须满足所在项目的核验和授权要求。请遵守 [X 开发者指南](https://docs.x.com/developer-guidelines) 和 [X 自动化规则](https://help.x.com/en/rules-and-policies/x-automation)，不将本适配器接入定时任务或循环批量操作。

## 接入条件

由使用者在本机的安全环境中为当前进程设置 OAuth 2.0 用户访问令牌 `X_USER_TOKEN`。勿把令牌写入聊天、配置、命令行参数、审阅页或仓库。无需输入 X 密码。没有令牌时仍可用导入的快照进行本地审阅。真实的预检、写入和回查会产生 [X API 用量](https://docs.x.com/x-api/getting-started/pricing)。

| 操作 | 所需权限 |
| --- | --- |
| 确认账号、读取作者和原帖 | `users.read`、`tweet.read`，查询关注关系时另配 `follows.read` |
| [回复一条帖子](https://docs.x.com/x-api/posts/create-post) | 另需 `tweet.write` |
| [关注一位用户](https://docs.x.com/x-api/users/follow-user) | 另需 `follows.write` |

## 预检与回执

入口先检查[同账号在途动作和间隔](pace.md)、数字用户 ID 及原楼检查点。只有 @用户名时不调用写入适配器。预检后会在同一写事务中重新检查并占位。成功回执与[自动记忆](workflow.md#公开交流记忆)同时提交。

1. [核对授权账号](https://docs.x.com/x-api/users/get-my-user)，按用户 ID 回查 [目标用户名](https://docs.x.com/x-api/users/get-user-by-id) 和 [当前关系](https://docs.x.com/x-api/fundamentals/data-dictionary)。用户名变化、关系信息缺失、屏蔽或静音时停止。
2. **回评与串门**会重读[目标帖](https://docs.x.com/x-api/posts/get-post-by-id)，比对作者、正文和对话归属。按 [X 自助 API 回复条件](https://docs.x.com/x-api/posts/manage-tweets/introduction)，只处理目标帖明确提及本账号或引用本人帖子的情况。关注关系本身不满足此条件。还会检查从目标帖最早版本起的[本人帖子](https://docs.x.com/x-api/users/get-posts)，最多读一页 100 条。发现既有回复、满页、分页提示或响应不全时不发。帖子字段按 [tweet.fields 指南](https://docs.x.com/x-api/fundamentals/fields) 请求，若账号所用接口不支持则停止。读回新帖，核实作者及直接父帖后返回本人回复链接。
3. **新粉回访**需对方仍关注本人、简介一致、本人尚未关注且没有在途申请。仅当接口明确返回 `following=true` 且没有待批准状态时，才将对方主页作为回执。
4. **本人最新发言**。评论和关注在上述检查后都会额外发起一次 GET，按已核对的本人 ID 取最新一页，最多 5 条，保留本人回复和主帖，排除纯转帖。这个请求会增加 API 用量。它不受目标帖时间限制，手机手发和其他任务的可见发言都计入。返回为空、身份或时间异常、检查过期时均不发出写请求。冷却时保存新时间，不占本轮额度。
5. `scripts/x_action.py` 只供上层单项流程调用。`preflight(account, item)` 返回本进程 60 秒内一次有效的凭单。`latest(plan)` 取本人时间线，随后写事务核对共享间隔并占位。须在本次读取开始后 15 秒内且原凭单有效时调用 `submit(plan)`。提交后如遇超时、错误、待批准或回查失败，保留待确认记录，先到 X 核实，禁止重发。一次预检通过不能保证期间无人从其他设备操作同一账号。

本文按 2026-12-15 查阅的接口说明编写。功能验证使用模拟响应，真实权限、计费、字段可用性和接收状态取决于使用者的开发者账户。
