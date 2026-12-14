# Omarchy plugin

The optional Spark plugin adds an inbox and calendar to the Omarchy bar.
The plugin uses read access to the CLI. Spark Desktop handles **Done** through its own interface.
English and Spanish follow the shell language.
Other languages use English. The shell locale controls the date and time format.

## Use the popup

Click the mail icon to open the popup. Middle-click it to focus Spark.
The accent color indicates mail in the inbox, including mail that you already read.
A calendar badge appears in the 15 minutes before a timed event.

**Inbox** shows up to five conversations per page. A number beside the sender shows the inbox message count for that conversation.
A dot marks a conversation with unread mail. The plugin groups CLI results by account and Spark conversation ID.
If the local database is unavailable, the plugin shows individual messages without a Done button.
**Unread only** asks Spark to filter the full inbox before it selects a page.
Click a message to open its thread. The helper validates the top-level link from `spark thread --json`.
It waits for a mapped window and checks that Hyprland focuses it.

**Done** acts on the open thread. Spark may mark it as read when it opens.
Click the checkmark or press `E` on a selected message.
You can mark several conversations in succession. The popup hides each row immediately.
Spark processes the queue in order. The plugin restores failed rows and refreshes the inbox after the last action.
The queue stays in memory. A shell restart discards pending actions.
The plugin forwards the thread link without moving or focusing the Spark window.

If Spark runs in the tray, the plugin finds its Wine prefix from the running process.
On systems with a silent `spark-background` workspace rule, the thread opens there.
If Spark already occupies your current workspace, you can see the thread open.

The Wine helper waits up to eight seconds for Spark to expose the thread controls.
It checks the sender and subject in the thread header before it invokes the toolbar button.
The plugin checks the selected message ID and subject separately from the thread title.
If another inbox thread uses either subject, the plugin stops before it clicks.
If the header, language, or layout differs from the expected one, the helper can fail to find the button.

If the conversation gains or loses an inbox message while it waits, the plugin skips the click.
After the click, the plugin checks that every original inbox message left the inbox and that no inbox messages remain in the conversation.
It never writes to the database or retries the click. If confirmation fails, check Spark before you retry.

**Calendar** groups up to 200 events by local date through the end of the week, including at least tomorrow.
The list excludes declined events. All-day events do not trigger the badge.
Click an event or inbox reminder marked **↗** to open the meeting in your default browser.
You can also select the event and press Enter.
The plugin uses the HTTPS conference link or a standalone HTTPS link in the location.
It shows the provider or host name and ignores links in notes.

Without a link, an event opens Spark's calendar. The reminder switches to the calendar tab.

| Keys | Action |
| --- | --- |
| Left and right arrows or `h` and `l` | Switch tabs |
| Up and down arrows or `k` and `j` | Select a row |
| Enter or Space | Open the selected row, or focus Spark if no row has focus |
| `e` | Open the selected thread in Spark and mark it as done |
| `u` | Toggle unread mail in the inbox |
| `[` and `]` | Go to the previous or next inbox page |
| `r` | Refresh mail and events |
| Escape | Close the popup |

## Install

This integration requires Omarchy and Hyprland. The main installer does not install it.

If you installed Spark before the desktop helper was available, run `./bin/build-wine-helpers.sh` from the repository root.
The helper requires `winegcc` at build time. Other plugin features work without it.

Install the plugin from the repository root.

```bash
./integrations/omarchy/install.sh
```

The installer links this directory into the user's Omarchy plugin directory.
It enables `local.spark-mail` before the tray in the right section.
It saves the previous shell configuration and any existing plugin under `archive/`.

Keep this repository in place after installation.
Run the installer again if you move the repository.

## Runtime

Start Spark Desktop and permit account reads in **Settings > AI Agents**.
Run `./doctor.sh` from the repository root to check the connection.

The plugin refreshes every minute. It reuses results from the last 15 seconds when you reopen the popup.
A page or filter change only requests mail. The badge uses cached event times.
If Spark closes or access fails, the plugin clears the results on the next check.
After a timeout it can show previous results in memory for up to five minutes.
The popup labels those results and offers **Retry**.

The plugin reuses `bin/spark` and its Wine environment. It never starts Spark during a background check.
**Open** starts the desktop if needed. The helper moves the window from the startup workspace when necessary.
Calendar navigation uses Spark’s internal `--dock-task-id=OPEN_CALENDAR_ACTION` argument, which can change after an update.

## Spark updates

When the updater confirms a newer release, click **Update Spark** beside **Open** to install it.
On narrow screens only the update icon appears.
The **Refresh** action at the bottom only reads mail and events.
The popup checks for releases when it opens. It remembers a current version for six hours.
After a failed check or a pending update, it checks again on the next open after five minutes.

The action opens a terminal through `xdg-terminal-exec`.
The terminal shows progress and waits for Enter if the update fails.
If Spark is current, the updater exits without a restart.
If a newer release exists, the updater backs up the stopped installation and restarts Spark through its existing launcher.
The plugin pauses mailbox queries during an update.
See [the update guide](../../README.md#update) for requirements and recovery.

## Checks

Run the parser tests and manifest check:

```bash
python3 -m unittest discover -s integrations/omarchy -p 'test_*.py'
omarchy plugin validate "$PWD/integrations/omarchy"
```

With CLI 1.4.4, live checks confirm the inbox, unread filter, calendar, and thread JSON format.
The automated tests use sample data for thread navigation and focus failures.
A live test with Spark 3.33.3.141968 confirmed **Done** on one English, single-message thread.
The preview uses synthetic data for navigation, layout, cache expiry, access loss, empty states, Done, meeting links, and action failures.

## UI screenshots

Run the screenshot fixture from the repository root:

```bash
python3 integrations/omarchy/preview/render.py
```

The fixture renders the current widget with sample data.
Its mock helper cannot invoke Spark or Wine.
It writes the inbox, calendar, and bar images to `docs/screenshots/`.

Use `--output /path/to/directory` to save previews elsewhere.
The fixture keeps its temporary files and diagnostics under the ignored `archive/` directory.
Review the generated images before committing them.

## Disable

```bash
omarchy plugin disable local.spark-mail
```
