# spark-mail-linux

Run [Spark Mail](https://sparkmailapp.com/) for Windows on Linux with Wine.
Two DLL shims prevent known crashes. Scripts handle launch, browser login, and native notifications.

This project is unofficial. Readdle does not support it.

**Verified:** Spark 3.33.3.141968 starts on Omarchy 4.6.1 with Wine 11.16.

<img src="docs/screenshots/spark-desktop.png" alt="Spark Desktop on Linux with an empty inbox" width="640">

## Install

Run these steps from the repository root on Arch Linux:

1. Download the official Windows `Spark.exe`. Follow [the installation guide](INSTALLATION.md#2-get-the-installer) to check the release and installer URL.
2. Run `./install.sh /path/to/Spark.exe`.
3. Launch Spark with `./run-spark.sh`. Use this command for later launches too.

The installer adds a desktop launcher and registers browser callbacks, deep links, and `mailto:` links.
The application, Wine prefix, and account state stay in this directory.

See [INSTALLATION.md](INSTALLATION.md) for dependencies, setup options, and troubleshooting.

## What works

Spark 3.33.3.141968 passed startup checks in an isolated Wine prefix.
The checks confirmed the runtime version, a visible window, and Foundation in the main process.
The live session also passed the window check and read-only CLI checks.

The notification watcher could read the live database.
Mail delivery, the calendar interface, attachments, and notification delivery still need checks on this version.

Spark 3.30.10 and 3.30.11 passed checks for login, inbox, calendar, mail delivery, attachments, and notifications.
Separate checks confirm host links, clipboard text, image paste, and DOCX, XLSX, and CSV attachments in drafts.

## Display scale

On Hyprland, Spark follows the scale of its monitor if Hyprland leaves XWayland windows at 1×.
For example, a 4K monitor at 160% gives Spark a scale of 1.6.
The scale changes about one second after you move Spark or change the monitor scale.

This needs `xrandr` and the Wine helpers from `./bin/build-wine-helpers.sh`.
Without them, Spark keeps the scale of the monitor that has focus at startup.

To use one fixed scale on every monitor, set `SPARK_SCALE=1.25` in `spark.local.env`.
Use `SPARK_SCALE=off` to leave the choice to Wine and Spark.
An explicit `--force-device-scale-factor` argument takes precedence.

## Diagnostics and privacy

Run `./doctor.sh` to check the Wine executable, prefix, Spark version, application files, patched imports, and desktop process.
On Hyprland it also checks the window and Foundation.
With Spark open, it checks the CLI version and read-only account access without printing account data.
The command exits with a nonzero status if a check fails.

To hide senders and subjects in native notifications, set `SPARK_NOTIFY_PRIVATE=1` in `spark.local.env`.
Quit Spark completely and reopen it to restart the watcher.
This setting leaves the inbox and the Omarchy popup unchanged.

## Spark CLI

![Spark CLI command list in a Linux terminal](docs/screenshots/spark-cli.png)

Start Spark Desktop. In **Settings > AI Agents**, permit access to the accounts you need.
Then run:

```bash
./bin/spark --help
./bin/spark --version
./bin/spark accounts
```

The wrapper reuses the desktop's Wine environment. Spark Desktop must remain open.

CLI 1.4.4 passed help, version, and read-only account, folder, inbox, and calendar checks with Spark 3.33.3.141968.
Triage and send operations remain unverified.

Use these read-only commands to filter the inbox, search across folders, or check your availability.
The CLI prints private data to your terminal.

```bash
./bin/spark emails --filter is:unread --page-size 5 --page 1
./bin/spark search --filter is:starred --page-size 5
./bin/spark availability --tomorrow
```

To add `spark` to your PATH, run these commands from the repository root:

```bash
mkdir -p ~/.local/bin
ln -s "$PWD/bin/spark" ~/.local/bin/spark
```

Ensure `~/.local/bin` is on your PATH. The command refuses to replace an existing file.
See [CLI maintenance](AGENTS.md#spark-cli) for agent skills and update checks.

## Omarchy plugin

The optional plugin shows the unified inbox and calendar in the Omarchy bar.
Switch between **Inbox** and **Calendar** with the left and right arrow keys.
Use **Unread only** to filter mail. Click an email to open its thread.

Click the checkmark or press `E` to mark the thread as done in Spark Desktop.
The popup hides each selected conversation immediately. The plugin invokes Spark’s **Done** button once per conversation in queue order. This requires only read access to the CLI.
If you installed an earlier version, run `./bin/build-wine-helpers.sh` to build the desktop helper.

Click an event or reminder marked **↗** to open its meeting link in your default browser.
Other events open Spark's calendar.

The mail icon shows pending emails. A calendar badge appears 15 minutes before an event.
The inbox also shows the next meeting during those 15 minutes.

<img src="docs/screenshots/omarchy-plugin.png" alt="Spark inbox with sample messages and an upcoming meeting" width="480">
<img src="docs/screenshots/omarchy-calendar.png" alt="Spark calendar with sample events" width="480">

<img src="docs/screenshots/omarchy-plugin-indicators.png" alt="Four bar states: empty inbox, pending mail, meeting soon, and both" width="600">

The plugin requires Omarchy, Hyprland, and Spark Desktop with CLI read access.
Run the installer from the repository root:

```bash
./integrations/omarchy/install.sh
```

See [the plugin guide](integrations/omarchy/README.md) for settings, checks, and screenshots with sample data.

## Update

Use the repository updater. Spark's internal update button bypasses the compatibility patches and backups.

```bash
./update-spark.sh
```

To check without changes, run `./update-spark.sh --check`.
When a newer release is available, the Omarchy popup shows **Update Spark** beside **Open**. **Refresh** only reloads mail and events.
If Spark is current, the updater exits without a restart.

The updater prepares and validates the new application before it stops Spark.
It backs up the current installation under `archive/`, replaces the application, and restarts Spark.
It preserves the Wine prefix and runtime.

The updater checks the runtime version, CLI help, and CLI version.
It checks the same main process twice, two seconds apart.
Both checks require a visible window and the Foundation DLL in that process.
The updater also attempts a read-only account query. These checks do not verify mail or calendar operations.

If startup fails, inspect the saved logs before recovery. The updater never restores older mailbox state automatically.

After successful checks, the updater keeps the newest complete backup and the newest update directory.
A partial copy does not count toward the backup limit.
Set `SPARK_KEEP_BACKUPS` in `spark.local.env` to keep more.
The updater requires the repository installation, a user systemd session, and Hyprland.
For custom application or prefix paths, use [the manual update and rollback procedure](AGENTS.md#update-spark).

## Limits

- Bubblewrap contains filesystem writes but retains network and display access. It is not a security sandbox.
- File dialogs use Wine's interface. Files copied from the host file manager can be inaccessible inside Bubblewrap.
- Image paste requires the optional helper on Hyprland. See [the image paste notes](docs/investigation.md#image-paste).
- Native notifications depend on Spark's database format. Spark updates can break them.

## Development

Read [AGENTS.md](AGENTS.md) for project rules and maintenance procedures.
See [the investigation](docs/investigation.md) for Wine failures and compatibility fixes.

See [feature ideas and maintenance priorities](docs/ideas.md) for proposed work.

Run both test suites without Wine or a live mailbox.

```bash
python3 -m unittest discover -s tests
python3 -m unittest discover -s integrations/omarchy
```

GitHub Actions runs both suites on pull requests and pushes to `main`.

Enable the commit guard:

```bash
git config core.hooksPath .githooks
```

Never commit application binaries, mailbox data, credentials, or logs.

## License

The project scripts use the [MIT license](LICENSE).

Spark belongs to Readdle. Download Spark from Readdle and follow their terms.
This repository contains no Spark or Microsoft code.
