# Omarchy plugin

The optional Spark plugin adds an inbox and calendar to the Omarchy bar.
It uses read-only CLI access. English and Spanish follow the shell language.
Other languages use English. The shell locale controls the date and time format.

## Use the popup

Click the mail icon to open the popup. Middle-click it to focus Spark.
The accent color indicates mail in the inbox, including mail that you already read.
A calendar badge appears in the 15 minutes before a timed event.

**Inbox** shows five messages per page. A dot marks unread mail.
**Unread only** asks Spark to filter the full inbox before it selects a page.
Click a message to open its thread. The helper validates the top-level link from `spark thread --json`.
It waits for a mapped window and checks that Hyprland focuses it.

**Calendar** groups up to 200 events by local date through the end of the week, including at least tomorrow.
The list excludes declined events. All-day events do not trigger the badge.
Click an event to open Spark's calendar. Spark does not select the individual event.
Click the meeting reminder above the inbox to switch to the calendar tab.

| Keys | Action |
| --- | --- |
| Left and right arrows or `h` and `l` | Switch tabs |
| Up and down arrows or `k` and `j` | Select a row |
| Enter or Space | Open the selected row, or focus Spark if no row has focus |
| `u` | Toggle unread mail in the inbox |
| `[` and `]` | Go to the previous or next inbox page |
| `r` | Refresh mail and events |
| Escape | Close the popup |

## Install

This integration requires Omarchy and Hyprland. The main installer does not install it.

Run this command from the repository root:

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
**Open Spark** starts the desktop if needed. The helper moves the window from the startup workspace when necessary.
Calendar navigation uses Spark’s internal `--dock-task-id=OPEN_CALENDAR_ACTION` argument, which can change after an update.

## Spark updates

Click **Update** beside **Open Spark** to check for a newer release and install it.
On narrow screens only the update icon appears.
The **Refresh** action at the bottom only reads mail and events.
The plugin makes no background update checks and does not cache release availability.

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
The preview checks tab navigation, keyboard scrolling, a narrow popup, cache expiry, access loss, and empty states.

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
