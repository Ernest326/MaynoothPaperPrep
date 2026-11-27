# MaynoothPaperPrep
A scraper for past papers with integrated LLM!
![screenshot](screenshot_updated_ui_dark.png)

This is a quick simple project that I made in order to aid me in my studies, and was also a fun excuse to mess around with web scraping lol

The project is still a work in progress. LLM note generation (study plans, sample questions, flashcards) is not finished yet.

## Setup

This project uses uv as the package manager. Details for setup can be viewed here: https://github.com/astral-sh/uv  
Once you have the uv package manager ready, run the following commands:

Simply clone this repo:
```
git clone https://github.com/Ernest326/MaynoothPaperPrep.git
```

Sync the packages (this also creates the virtual environment):
```
uv sync
```

You do not need to activate the virtual environment — `uv run` handles that for you.

And run the code!
```
uv run main.py
```

Add `--debug` for verbose logging:
```
uv run main.py --debug
```

### API key

Note generation needs an OpenRouter API key. Create one at https://openrouter.ai/keys, then either:

- enter it in the app's AI settings field, or
- export it before launching:

```
export OPENROUTER_API_KEY="sk-or-v1-..."
```

The key is stored with `keyring` in the OS keychain rather than in the repo, so never commit it.

## Build

Build a standalone desktop app with PyInstaller (run from the repository root):

```
uv run --group build pyinstaller packaging/MaynoothPaperPrep.spec
```

The result is `dist/MaynoothPaperPrep.app` on macOS and `dist\MaynoothPaperPrep\MaynoothPaperPrep.exe` on Windows. Pushing a `v*` tag builds both and attaches the zips to a GitHub release. See [packaging/BUILD.md](packaging/BUILD.md) for details and known limitations.

## Logging

Logs go to the platform log directory (`~/Library/Logs/MaynoothPaperPrep` on macOS, `%LOCALAPPDATA%\MaynoothPaperPrep\Logs` on Windows, `~/.local/state/MaynoothPaperPrep/log` on Linux) and rotate at 5 MB with 5 backups. The default level is INFO; pass `--debug` for DEBUG.

## How it works?
The project runs a basic interface using handles web requests+session via requests package and scrapes the web data using BeautifulSoup
The UI runs on QT with multiple threads for UI and Scraper
