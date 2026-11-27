# Building the desktop app

PyInstaller does not cross-compile: build on macOS for macOS and on Windows for
Windows.

## Local build

From the repository root:

```
uv run --group build pyinstaller packaging/MaynoothPaperPrep.spec
```

Add `--noconfirm` to overwrite an earlier `dist/` without being asked. Release
builds use Python 3.13; to match them locally, set `UV_PYTHON=3.13` (this
recreates `.venv`).

| Platform | Output |
| --- | --- |
| macOS | `dist/MaynoothPaperPrep.app` |
| Windows | `dist\MaynoothPaperPrep\MaynoothPaperPrep.exe` (ship the whole folder) |

## What is bundled

- `util/modules.json`, the module catalogue
- `assets/icon.png`
- `assets/icon.icns` (macOS app icon) or `assets/icon.ico` (Windows exe icon)

PySide6, keyring, cloudscraper and markdown are handled by the hooks shipped
with PyInstaller and `pyinstaller-hooks-contrib`.

## Releasing

1. Set `version` in `pyproject.toml` (it becomes the macOS bundle version) and
   run `uv lock`.
2. Commit, then push a tag such as `v0.1.0`.
3. `.github/workflows/release.yml` builds on `macos-latest` and
   `windows-latest` and attaches one zip per platform to the GitHub release.

## Known limitations

- **Output folder on macOS:** the default is `./papers`, relative to the working
  directory. An app opened from Finder starts in `/`, which is read-only, so
  choose an output folder in the app before downloading.
- **Unsigned builds:** the macOS app is only ad-hoc signed and not notarised,
  so Gatekeeper blocks a downloaded copy until it is allowed under System
  Settings > Privacy & Security. Windows SmartScreen shows a similar warning
  ("More info" > "Run anyway").
- **Architectures:** `macos-latest` is Apple silicon, so there is no Intel Mac
  build.
- **Window icon:** `icon.png` is bundled, but the app does not yet set it as the
  Qt window icon.
