# Weekly X review and archiving

[Docflow](../README.md) · Run commands from the repository root.

In the author’s setup, every Monday at 03:00 Madrid time, a macOS LaunchAgent starts the review of
the previous week. Python filters the weighted sample locally. GPT-6.1 Terra
shortlists up to 200 posts, then GPT-6.2 Sol ranks 50 and writes Spanish
summaries. Playwright verifies each Like on X, targeting the last post in a
same-author thread. The regular Docflow import archives the liked posts later.

## Configure X access

Load `~/.docflow_env` and install the [Python and Chromium dependencies](imports.md#requirements). Set the variables for your account using these placeholders.

```bash
export OPENAI_API_KEY=...
export DOCFLOW_BASE_DIR="/path/to/BASE_DIR"
export TWEET_LIKES_STATE="$HOME/.secrets/docflow/x_state.json"
export TWEET_LIKES_URL=https://x.com/your_handle/likes
export TWEET_LIKES_MAX=50
export TWEET_POSTS_URL=https://x.com/your_handle
export TWEET_POSTS_MAX=50
export TWEET_REPLIES_URL=https://x.com/your_handle/with_replies
export TWEET_REPLIES_MAX=50
```

Keep `TWEET_LIKES_STATE` outside the repo so cleanup operations do not delete it.
When a liked thread starts as a reply to another author, the downloaded thread
includes that external parent tweet first and preserves its author attribution.
If `TWEET_POSTS_URL` is set, the tweet pipeline also downloads your published tweets, reposts, and replies and tags them separately from likes. Replies are read from `TWEET_REPLIES_URL`, or from `<TWEET_POSTS_URL>/with_replies` when that variable is unset.
The replies scan stops after 20 scrolls without new tweet IDs or additional
visible articles, or after 30 scrolls in total. Repeated response payloads do
not count as progress. It logs progress every five scrolls and warns when the
total limit is reached, since that scan may be incomplete. Responses from the
last scroll are parsed before stopping.
It reads replies from X's `UserRepliesTimeline` operation (also recognizing
`UserTweetsAndReplies`). If no replies payload arrives, it reports an
unverified scan instead of claiming that there are no new replies.

One-time browser state creation:

```bash
python utils/create_x_state.py --state-path "$HOME/.secrets/docflow/x_state.json"
```

The private corpus is read from `BASE_DIR/state/x_weekly/corpus.json`. It must
contain exactly 50 objects with `handle` and an integer `weight` from 1 to 100;
the file stays outside the repository.

`collect` and `apply` open a visible Chromium window using the session from
`TWEET_LIKES_STATE`. Run them from a logged-in macOS desktop session.

## Run the review

The weekly job saves checkpoints under `BASE_DIR/state/x_weekly/`. Collection, editorial selection, and idempotent
liking can also run separately. The scheduled entry point and the manual `apply` command both place real Likes on the signed-in account. Use `plan` to check the week and corpus first.

```bash
# Scheduled entry point (Monday 03:00 local time, com.domingo.docflow.x-weekly)
bin/docflow_x_weekly.sh

# Individual stages for manual operation
python utils/x_weekly_review.py plan --start 2026-08-10
python utils/x_weekly_review.py collect --start 2026-08-10
python utils/x_weekly_review.py prescreen /path/to/2026-W33.json
python utils/x_weekly_review.py review-pool /path/to/2026-W33.json --offset 0 --limit 80
python utils/x_weekly_review.py select /path/to/2026-W33.json /path/to/selection.json
python utils/x_weekly_review.py apply /path/to/2026-W33.json
python utils/x_weekly_review.py status /path/to/2026-W33.json
```

The scheduled script loads `~/.docflow_env` and uses `python3` by default.
Set `PYTHON_BIN` in that file to select the interpreter with Docflow's
dependencies, for example `export PYTHON_BIN="$HOME/.venvs/docflow/bin/python"`.
Use an absolute path for launchd, which may have a different PATH.

The weekly run uses GPT-6.1 Terra to shortlist up to 200 posts and GPT-6.2
Sol to rank the final 50 and write Spanish summaries. Both prompts reflect
the author's reading interests and serve as working examples. To tailor the
topics and editorial criteria, edit `SCREEN_PROMPT` and `EDITOR_PROMPT` in
[`utils/x_weekly_review.py`](../utils/x_weekly_review.py) before starting a new week.
Keep the ID and output format requirements in both prompts.

## Screening and editorial selection

`review-pool` reads a completed checkpoint and prints only sampled candidates
grouped by author. The local filter removes duplicate text, selected promotional
and locked posts, and posts under five words without a recognized link.
If fewer than 50 remain, it uses the whole sample. Before selection, prescreen sends compact posts and author handles to
GPT-6.1 Terra with low reasoning effort in batches of 70 using OPENAI_API_KEY.
It saves scores after each batch and keeps up to 200 posts. Rerun prescreen
to resume. Samples of at most 200 local rows skip API calls. Short IDs
(R1, R2, ...) refer to the local rows and may have gaps after screening. Copy these strings into the selection JSON
for that same completed week. Keep the checkpoint fixed between review and
selection. The select command resolves them to X IDs before recording the
ranking. Use `--full` for the entire sample with real X IDs. Each row includes
the captured text and an asterisk if truncated. Advance `--offset`
by the number of rows returned to read the next page. The command leaves the
checkpoint untouched and rejects a failed collection or a pool below 50.

The selection JSON must contain exactly 50 objects with `id`, `summary`, and
`topic`. Collection creates a deterministic weighted review pool: weight 100
includes every candidate, while lower weights introduce reproducible sampling
based on the ISO week and tweet ID. Both collection and liking retry uncertain
operations, persist atomic checkpoints, and stop early after repeated failures.
The helper only marks the selected tweets as likes; it does not run the docflow
pipeline or write documents to `Incoming`. The regular tweet queue downloads
those new likes later. When a selected tweet belongs to a same-author thread,
the helper marks the last tweet in that reply chain so regular ingestion can
recover the complete thread.

## Like confirmation and recovery

`apply` reuses an authenticated Chrome context, with a fresh page per attempt.
Actions are spaced by 12 seconds; transient retries wait 30 seconds (doubling
for additional attempts). After repeated failures or HTTP 429, it waits three
minutes and makes at most one automatic recovery pass over unconfirmed items.
An interrupted cooldown is saved as `application.retry_not_before` and honored
by the next invocation. Exhausted recovery also sets a three-minute cooldown.
Login/account challenges, CAPTCHA and HTTP 401/403 stop the batch immediately.

Only an article containing the exact target status link can be clicked. Missing
thread detail stops that attempt rather than assuming the anchor is the final
thread tweet. A click without confirmation remains `uncertain`; the next attempt
checks whether the target is already liked before attempting any click. Only
`liked` and `already_liked` count as confirmed. Failures keep their phase, error
category and relevant HTTP status/path in the checkpoint, plus a local screenshot
under `state/x_weekly/<WEEK>-diagnostics/`. Diagnostics exclude request headers,
cookies and URL query strings. These are local technical files, not documents
for ingestion. No browser automation can guarantee that X remains available;
`status` must still report 50 confirmed Likes before the run is successful.

## Weekly archive

After tweet ingestion, the pipeline resolves the latest saved weekly selection
to an explicit downloaded-file manifest (`state/x_weekly/<WEEK>-downloads.json`).
It matches selected IDs or their recorded thread Like targets against source
metadata, never by download date or mentions in the body. Partial batches are
reserved even if X has not confirmed every Like; Like status does not determine
membership or whether an already downloaded file can be consolidated. Missing
selected captures are added to the normal tweet retry queue, including when the
tweet never appeared in recent Likes. A normal run processes the retry queue once more
using saved URLs without scanning timelines again, then checks the manifest again.
Any remaining gaps are logged and queued for the next run. Once all 50
selected IDs are represented, the existing consolidation renderer produces
`Tweets semana <WEEK>.md` and `.html` in the saved editorial order. A shared
downloaded thread appears once;
X articles stay in Posts and are linked from the weekly document. These source
files are excluded from daily consolidation. Other tweets keep the daily flow.
New X articles and external articles from selected tweets or their captured
threads receive 🐦 in the display title when archived in Posts. The prefix
keeps the existing publication date and is stored separately from the filename.
Both `tweets` and `tweets --retry-only` also archive queued weekly links in Posts
with 🐦 in the title. Unrelated links stay queued for the normal URL import.

To retry the saved liked-tweet queue without scanning X timelines, run
`bash bin/docflow.sh tweets --retry-only`. This uses the shared ingestion lock and
runs the weekly consolidation after archiving the recovered tweets. Timeline scans and authenticated
tweet downloads use a visible Chromium window. A login wall, CAPTCHA or rejected
session stops the run and leaves the remaining URLs queued.

To inspect or explicitly consolidate a saved weekly selection:

```bash
source ~/.docflow_env
python -m utils.build_daily_tweet_consolidated --weekly-state "$DOCFLOW_BASE_DIR/state/x_weekly/2026-W40.json" --dry-run
python -m utils.build_daily_tweet_consolidated --weekly-state "$DOCFLOW_BASE_DIR/state/x_weekly/2026-W40.json"
```

Re-running an unchanged, complete manifest leaves its consolidated files alone.
When a missing download becomes available, the weekly manifest is resolved again.

## Daily imports

Dedicated daily tweet consolidation runner:

```bash
bash bin/docflow_tweet_daily.sh
```

Behavior:

- Loads `~/.docflow_env` if present.
- Runs `bin/build_tweet_consolidated.sh --yesterday --capture-source all`.
- Rebuilds intranet browse/reading/done pages when consolidation succeeds.

Tweet queue from likes feed (and optionally your published tweets/reposts/replies if `TWEET_POSTS_URL` is configured):

```bash
bash bin/docflow.sh tweets
```

When tweets are downloaded, docflow scans each captured tweet block for the
first external article-like URL and appends it to `Incoming/links.txt`. It
ignores X/Twitter URLs, `t.co`, tweet media, and quoted-tweet bodies, and skips
URLs already queued or present in `processed_history.txt`. In the full `all`
pipeline, those queued links are downloaded immediately because `tweets` runs
before `urls`.

Daily consolidated tweets helper:

```bash
bash bin/build_tweet_consolidated.sh
bash bin/build_tweet_consolidated.sh --capture-source posted
bash bin/build_tweet_consolidated.sh --capture-source all
bash bin/build_tweet_consolidated.sh --day 2026-02-13
bash bin/build_tweet_consolidated.sh --day 2026-02-13 --capture-source posted
bash bin/build_tweet_consolidated.sh --all-days
bash bin/build_tweet_consolidated.sh --all-days --capture-source all
bash bin/build_tweet_consolidated.sh --all-days --cleanup-existing
```

By default, `bin/build_tweet_consolidated.sh` builds liked-tweet consolidations (`Tweets YYYY-MM-DD`).
Use `--capture-source posted` to build published/reposted/reply-tweet consolidations (`Tweets posted YYYY-MM-DD`),
or `--capture-source all` to process both families in one run.

By default, daily grouping for tweet source files uses a local rollover hour at `03:00`
to include just-after-midnight downloads in the previous day. Override with
`DOCFLOW_TWEET_DAY_ROLLOVER_HOUR` (`0`-`23`) when needed.

Each entry in a daily consolidated tweet HTML has a stable anchor, preferably
`tweet-<tweet_id>`. Source tweet Markdown gets `tweet_consolidated_url` pointing
to `/tweets/raw/.../<consolidated>.html#<anchor>` and
`tweet_consolidated_anchor` with the anchor id. These fields are kept in the
Markdown source so future search/index features can surface tweet Markdown and
open the reader at the consolidated entry.

`--cleanup-existing` removes source tweet `.html` files for consolidated days and keeps source `.md`.
Markdown sources whose HTML is removed are marked as `docflow_render_status: markdown_only`
and have stale `docflow_html_path` removed without changing their `mtime`. Tweet HTML files
already in Reading or Done are kept with their existing state and highlights.
