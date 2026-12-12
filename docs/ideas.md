# Feature ideas and maintenance

These are proposals. Each item includes a way to check the result.

## Feature ideas

1. **Add a diagnostic command.** Check the installed version, patched imports, Wine prefix, window, and CLI connection separately.
   Report only pass or fail for account access. Test the output with fake credentials and message data.
2. **Add private notifications.** Let users hide the sender and subject on shared screens.
   Check that the watcher passes only a generic alert to `notify-send` when privacy mode is active.
3. **List rollback options.** Show the Spark version, date, and available files for each backup.
   Flag incomplete copies. Keep the command read-only so it cannot overwrite newer mail.

## Maintenance priorities

1. **Test launches from editor terminals.** Cover `ELECTRON_RUN_AS_NODE` in the launcher tests.
   Check whether the desktop launcher can clear it without changing CLI behavior.
2. **Check window recovery on Hyprland.** Test a tray close, a monitor disconnect, and a second launch separately.
   Record the window state and process identity without window titles. Confirm that the launcher restores a visible window.
3. **Test delivery after a Spark update.** Use a test account with permission to send mail.
   Check one incoming notification, one attachment, and one calendar event. Record desktop results separately from CLI reads.
4. **Test interrupted updates.** Simulate a full disk and termination between each application move.
   Check that the previous application remains recoverable and that the updater preserves the newest mailbox state.
