# Fomkins AI · 18 Beta

<img src="ui/Fomkins.png" width="72" alt="Fomkins AI">

Local GPT-OSS 20B chat and bounded Mac actions, with a Swift/WebKit shell and an MLX backend.
[Инструкция на русском](docs/README.ru.md) · [Verification before release](docs/RELEASE.md) · [Benchmarks](docs/CLUSTER.md)

## Update a working 17.2 or 17.3 install

Quit Fomkins AI and GPT-OSS with Command-Q. From this source directory on macOS 15+ (Apple silicon, Xcode Command Line Tools):

```bash
bash install.sh
```

This first upgrade to v18 reuses the existing MLX environment and model. Keep the original installation on disk. A copy of one local history database is migrated. The previous 17.3 app bundle, if present, moves to the runtime backup. Only the known Fomkins desktop link is switched. The old 17.2 app remains available. For a separate new Mac without an existing installation, use native Python 3.12 and `bash install.sh --fresh` to install dependencies and download the pinned model (~11.2 GB). This is an unsigned distribution of source code, compiled and ad-hoc signed locally. Native startup, dependency compatibility, Metal speed and OS permissions require real Mac testing.

## Assistant

- On-device chat, explicit memory, history search, queued messages and Markdown.
- Supported Mac app launches, switching, standard Finder locations, local file search, limited cleanup with review, Safari navigation and selected document analysis.
- Explicit Python application requests with a destination can generate a new multi-file project from the local model. Files are checked for allowed names and Python syntax, written to a new folder, then optionally sent to VS Code. There is also a separate ready-made task manager recipe. No Docker or automatic project execution.
- A supported tool plan can be inferred for some indirect requests. The user reviews model-inferred plans. Direct actions use narrow rules. There is no unrestricted GUI control or background screen monitoring.

Start with “Что ты умеешь?” in the desktop app. Local history is unencrypted. Websites and searches use the network. Model output may be incorrect. Review generated code before trusting or running any project.

## Code map

| Path | Role |
|---|---|
| macos/ | Native window, file chooser, PDF extraction and app-state helper |
| ui/ | Local chat view, task queue and agent step progress |
| core/desktop.py | Request handler, SQLite journal and serial queue |
| core/agent.py, builder.py, recipes.py | Action plans, project validation, generation and built-in recipe |
| core/router.py, search_tools.py, safari.py | Navigation, service context and file-name search |
| core/chat.py, inference.py, quality.py, memory.py | Prompt budget, MLX, loop detection, retrieval |
| core/filesystem.py, mac_tools.py, actions.py, documents.py | File operations, app discovery, document processing, cleanup review |
| core/journal.py, compatibility.py, wikipedia.py | Earlier data formats and command compatibility |
| scripts/ | Upgrade, model setup, offline checks and benchmark |
| tests/ | Cross-module and UI tests, alongside module self-tests |

MIT for project source. Model and package licenses are separate. See [Third-party notices](THIRD_PARTY.md) and [Security](SECURITY.md). No affiliation with OpenAI or Apple.
