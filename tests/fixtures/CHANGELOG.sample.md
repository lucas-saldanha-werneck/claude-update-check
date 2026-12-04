# Changelog

## 2.1.336

- Added hooks and a status line to the settings that an organization applies from its admin console
- Added for mods: `$.process.open` to hold a long-lived child process
- Added a `claude plugin validate` warning for a plugin with files in its `bin/` folder; `--strict` now fails on such a plugin
- Fixed the status line's `used_percentage` and `remaining_percentage` to count against the auto-compact window,
  like `/context`; for the full window, use `total_input_tokens / context_window_size`
- Fixed `claude -p --resume` and `--continue` failing when the session's saved name isn't text
- Fixed a rare freeze when a long edit changed thousands of lines
- Windows: Fixed the status line flicker in narrow terminals
- macOS: Fixed a popup that appeared twice
- [VSCode] Fixed the status line of the plan tab
- [Claude Code on the web] Improved Outputs: a Show earlier files button

## 2.1.335

- Fixed the `Stop` hook not running after Esc
- Fixed the `Stop` button in the toolbar looking disabled
- Added `MY_SETTING_VAR` support to the sandbox
- Improved Glob speed in large repositories

## 2.1.334

- Fixed an old problem

