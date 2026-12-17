# X Garden

An Agent Skill for X creators. Find topics, write posts, typeset illustrated guides, check research claims, catch missed replies and revisit people you follow. Instructions and review pages are primarily in Simplified Chinese. An agent can draft in the language of the conversation.

[Published releases](https://github.com/MuelsyseStudio/x-garden/releases/latest) · [中文说明](README.md) · [Try it](#try-it) · [Analytics](references/monitor.md) · [Skill](SKILL.md)

Extract the ZIP and place the `x-garden` folder in your project's `.agents/skills/` directory. Back up an existing installation first. Open `examples/garden-demo.html` locally to try the review page without signing in to X.

## Editorial workflow in 0.8.1

Open the same project root in Codex, Antigravity or DeepSeek Harness with filesystem skills enabled. Ask for `x-garden` or point the assistant to `.agents/skills/x-garden/SKILL.md`. See [portable instructions](references/portable.md) for text-only assistants. Each host needs its own authorized tools and data access.

The [editorial workflow](references/editorial.md) separates drafts from private evidence. For investment-related content, use the [research workbench](references/research.md) to verify industry evidence, methods, conflicts and the independent review ledger. No private database or credentials are included. Without access, keep the draft unverified.

Run `python -B scripts/garden.py doctor` to check local dependencies. Try `python -B scripts/garden.py book examples/book.json my-book --theme both` for two [Chinese layouts](references/illustrated.md), mobile previews, alt text and an offline reader. PNG output needs Pillow and local fonts. Use `--theme html` for a text-only reader. On Windows, staging inherits permissions from the selected output directory. The renderer checks simple division percentages and flags long captions and repeated formulas. The offline `evidence` command lists gaps in local research receipts. The `proof` command checks file hashes only. None of these commands connects to X.

For an explicitly approved comment before following someone, attach a [single original post](references/pace.md#新粉原帖) to the existing follower review using Computer Use. Both actions reserve the same account slot separately and share the original limits. Ordinary visits still require a followed author.

[English-language discovery](references/english.md) can include authors you do not follow yet. Ask for original work on AI development or US equities research and get links and reasons to read each author. Replies, likes and follows require separate authorization for the current visit. Each action uses the shared account interval and a browser check.

## Follow-back preference in 0.7.2

The [account preference](references/inbox.md#互粉号回关开关) defaults to off. Use `python -B scripts/garden.py mutual ACCOUNT --on` to include reciprocal-follow accounts when reviewing commenters and new followers. Verify that the person follows you and you do not already follow them. Use `--off` to restore the usual selection. Neither command changes any relationships on X.

## Following commenters after a reply in 0.7.1

When the user authorizes both actions, [review the commenter’s profile](references/inbox.md#回复后关注留言者) after confirming your own reply on your thread. Check recent work and the current relationship. Distinguish following back a reader from following a new author. Both actions count toward the same account interval, 70 seconds by default. Reading the profile counts toward the wait. No follower import is needed.

## One working tab and topic research in 0.7.0

[Browser checks](references/browser-check.md) visit Posts and Replies in sequence in one tab before reserving and again before clicking. The agent returns to the thread, checks the target and revisits the draft. After a verified receipt, it goes back to the list and checks the reading position or closes only the temporary tab it created. Unsaved work, a changed account or an uncertain result pauses the visit. Updated workflows coordinate through one account slot on the same local ledger. Reload the new helpers when upgrading.

[Topic research](references/scout.md) compares originals at the same age against the author's previous observations. It surfaces questions from distinct readers and keeps saves and attributed follows visible even on lower-reach posts. The example below uses fictional records. No posting, account connection or background schedule is involved.

```shell
python -B scripts/garden.py scout examples/scout.json
```

## More natural replies in 0.6.0

“Thanks, that worked!” can end a conversation. “Thanks, that worked. Can I restore the backup?” still needs an answer. Both the shortlist and the inbox recognize a few clear endings on your threads and keep follow-up questions for review.

The [drafting guide](references/voice.md) asks the agent to read the whole exchange, answer the actual question and leave out unnecessary follow-ups. If someone asks what works offline, a verified answer might be “You can read offline. Search still needs a connection.”

Run `python -B scripts/garden.py voice recent garden_demo --demo` to compare up to five saved excerpts from confirmed demo replies. The command returns an empty list if there are none. It reads local records, never adds style samples and never posts to X.

## Try it

Open the sample locally in a browser. All examples are fictional. To run your own session, put the folder at `.agents/skills/x-garden` in your project. Select `$x-garden` and try the following request.

> Use the skill’s examples/visits.json offline. Pick two posts from people I follow, draft one specific reply, and give me a local review page. Do not send or follow.

Python 3.10+ with the standard library is sufficient for interactions and text previews. Your existing agent drafts the text. No local model, background job or account token is required for offline use.

```shell
python -B scripts/garden.py plan examples/replies.json examples/visits.json --top 5 --drafts 2 --comments 0 --follows 0 --page review.html
python -B scripts/garden.py import-edits SESSION DOWNLOADED_FILE.json
python -B scripts/metrics.py examples/metrics.json
python -B -m unittest discover -s tests -v
```

Replace SESSION with the ID from plan. Edit in review.html, export the edits and substitute the file path before importing. Use `plan OTHER_SNAPSHOT --join SESSION` to share the original time and action limits. `show SESSION` resumes an existing session. The first followers snapshot establishes a baseline unless you explicitly include existing followers. [Examples](examples/) illustrate all three input formats.

## Interaction monitoring in 0.5.0

[Monitor](references/monitor.md) combines official X Analytics exports with confirmed receipts. The local dashboard covers account days, replies at 1/24/72 hours, visits, peer trends, followed-post velocity alerts, relationship history and conversion. It separates public views from official impressions and leaves unsupported rates blank. Use a new output path each time and pass the latest cumulative snapshot with `--previous` on your next run. No publishing, background collection or notifications are enabled.

```shell
python -B scripts/garden.py monitor examples/monitor.json --page demo-view.html --snapshot demo-point.json
```

## What changed in 0.4.1

The shared interval defaults to 70 seconds. To change it for one account, use `pace ACCOUNT --seconds 90` with a positive whole number of seconds. Use `pace ACCOUNT --reset` to restore 70 seconds. The setting persists and recalculates the remaining wait from the latest activity. Resolve any pending receipt first. Changing the interval never grants permission to post.

Before each live action, the agent checks the account’s latest visible reply or post, including activity from a phone or another task. [Computer Use](references/browser-check.md) counts the same post only once across the two timelines. A change stops the action. Keep the original reservation and recheck only if you know no click was attempted. The optional [API adapter](references/action.md) makes an additional timeline GET before reserving. Missing or expired evidence blocks the action. X may delay updates, and the skill cannot prevent independent clients from posting.

## Core features

- [Account pacing](references/pace.md) allows one pending action per account across sessions sharing a SQLite database. Wait the configured interval after the later of the latest visible post and the latest local confirmation. `pace ACCOUNT` shows local state. A live reservation also requires a fresh `--latest` observation.
- [Inbox coverage](references/inbox.md) combines profile and pinned posts, mentions, recent replies, nested conversations, collapsed branches and a final recheck. Run `plan examples/inbox.json` and `inbox garden_demo --demo` to see two unexpanded items. The checks reflect the snapshots you supply.
- [Local memory](references/workflow.md) records confirmed interactions and up to 90 characters from your final reply. Use `history ACCOUNT` to inspect receipts. The next session shows two recent interactions. When the browser exposes only a handle, omit the numeric user ID. Verify the contact before using provisional history. Numeric and handle records stay separate. Use `plan --no-memory` to turn off new automatic notes and inbound counts. Receipts and deduplication remain active.

## Review workflow

One invocation can combine multiple snapshots for review. Earlier files get first use of the shared candidate limit. The page shows thread context, the direct parent, the exact target and previously recorded interactions. Skip for this session, snooze for a week or dismiss a single item until restored. When visiting friends, local ranking considers outstanding promises, reciprocal conversations and time since contact. Coverage is partial.

Use `notes ACCOUNT --open` to see outstanding promises, `resolve ACCOUNT NOTE_ID` to mark one complete and `friends ACCOUNT` for recorded contacts. Save [writing examples](references/voice.md) only by explicit choice. The separate [metrics tool](references/metrics.md) compares your supplied counts by post type and observation window, keeping attributed follows separate from net growth.

Back up the database before upgrading. The first connection migrates old notes and promises and preserves earlier receipts for pacing. Reconcile pending actions from older versions before proceeding. Older sessions do not gain automatic excerpts. Old snapshots without a parent ID require review. Avoid sharing a database between versions.

## Live use

Store personal configuration, snapshots, exports and the local database outside the repo. The default storage location is `~/.x-garden`. The database and exports are plaintext. Review the privacy settings of your agent before sharing any input with it.

The optional [reader](references/reader.md) fetches a limited page using a user OAuth token from the environment. Only use it with permission to incur [API charges](https://docs.x.com/x-api/getting-started/pricing). Mentions and the home timeline are partial views. The [single-action adapter](references/action.md) supports one explicitly chosen target and reviewed action. No browser autoposting, bulk follows or autonomous engagement. Unknown outcomes hold a slot until reconciled. X limits [self-serve replies](https://docs.x.com/x-api/posts/manage-tweets/introduction) to explicit mentions or quotes of your posts. Observe the [automation rules](https://help.x.com/en/rules-and-policies/x-automation) and your host’s confirmation requirements.

The tests use mocked responses. The optional offline browser test runs with `node tests/test_browser.cjs` if Node.js, Playwright, Chromium and Python are already installed. Set `CHROME` to a local Chromium executable if necessary. Live API permissions and behavior may vary. Independent project, unaffiliated with X. Version 0.8.1 · [MIT](LICENSE).
