# Feature ideas and maintenance

These are proposals. Each item includes a way to check the result.

## Feature ideas

**List rollback options.** Show the Spark version, date, and available files for each backup.
Flag incomplete copies. Keep the command read-only so it cannot overwrite newer mail.

## Maintenance priorities

1. **Check window recovery on Hyprland.** Test a tray close, a monitor disconnect, and a second launch separately.
   Record the window state and process identity without window titles. Confirm that the launcher restores a visible window.
2. **Test delivery after a Spark update.** Use a test account with permission to send mail.
   Check one incoming notification, one attachment, and one calendar event. Record desktop results separately from CLI reads.
3. **Test interrupted updates.** Simulate a full disk and termination between each application move.
   Check that the previous application remains recoverable and that the updater preserves the newest mailbox state.
