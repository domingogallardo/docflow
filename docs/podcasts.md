# Daily Snipd import

[Docflow](../README.md) · Run commands from the repository root.

Save a clip in Snipd. While the vault is open, Snipd Official syncs one note
per episode to `Snipd/` in Obsidian. In the author’s setup, at **23:45 Madrid time**, Docflow checks
for clips saved today or yesterday and updates the complete episode in
**Browse → Podcasts**. If you finish an episode the next day and save another
clip, the same entry gains the new clip and appears under the latest download date.

## Configure the Obsidian vault

[Snipd Official for Obsidian](https://support.snipd.com/en/articles/12750692-sync-your-snips-to-obsidian)
syncs all snips hourly while the vault is open. Keep the default episode
and snip templates and the `Snipd` folder separate from `Incoming` and
`Podcasts`. Docflow reads one note per episode and stages a copy in
`Incoming`. The iCloud Downloads importer skips manual snip exports.

At 23:45 Madrid time, `computer-ops/ops/bin/docflow_snipd_daily.sh` selects
notes whose `last_snip_date` falls today or yesterday. It extends the window
after a missed run. A saved snip is required to detect listening activity.
The normal podcast processor renders the entire episode with a cover, linked
index, playback links and speaker-labelled transcripts.

Docflow skips unchanged notes and checks that previously synced snips are
present before replacing an episode. Older phone exports use different clip
IDs, so Docflow updates them only when the number of snips increases.
Existing show notes are retained when the new note omits them.

Preview the last two days, then run the same import through the shared lock:

```bash
source "$HOME/.docflow_env"
python3 snipd_sync.py "$DOCFLOW_BASE_DIR/Snipd" --last-days 2
bash bin/docflow.sh --snipd-sync "$DOCFLOW_BASE_DIR/Snipd" --last-days 2
```

Omit `--last-days` to check the full vault.
