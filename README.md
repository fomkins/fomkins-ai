# Fomkins AI

<img src="ui/Fomkins.png" width="72" alt="Fomkins AI logo">

A local-first desktop assistant for Apple silicon, powered by GPT-OSS 20B through MLX. **17.3 Public Preview**.

[Русская документация](docs/README.ru.md) · [Two-Mac benchmarking](docs/CLUSTER.md) · [Release checklist](docs/RELEASE.md)

## Features

- Native macOS window with dark chat interface, Markdown, code and tables, separate messages, history search and local user-managed memory.
- Russian and English commands for supported tasks: open public websites or apps, search the web and YouTube, find local files, create folders and template projects, check Python syntax.
- Multi-step agent with visible plans, cancellation between steps and confirmation for model-inferred or sensitive actions.
- Local model generation metrics, plus a separate fixed-workload benchmark.
- Local SQLite history; no model weights, user history or credentials in the repository.

Local inference does not require an online AI API. Explicit web navigation and search require internet; macOS permission prompts still apply.

## Install

Requirements: Apple silicon Mac, macOS 15+, native Python 3.11–3.13 (3.12 recommended), Xcode Command Line Tools, enough free disk for the ~11.2 GB model and dependencies (keep at least 20 GB free). 16 GB unified memory is a tight configuration; close other heavy applications.

Install from the extracted source directory:

```bash
bash install.sh --check-only
bash install.sh --download-model
```

Already have compatible MLX GPT-OSS 20B weights in the old installation?

```bash
bash install.sh --reuse-model "$HOME/GPT-OSS/model"
```

This creates a separate app under `~/Applications/Fomkins AI.app`, with runtime and fresh local history under `~/FomkinsAI`. Reuse makes a model symlink; it does not duplicate or delete the original weights. Do not remove the original model while it is linked. The installer never upgrades/overwrites the existing GPT-OSS installation. The app is compiled and ad-hoc signed locally, not notarized. No administrator access is required by this installer.

## Try

- «Открой гет хаб в сафари»
- «Открой YouTube», then «найди в нём ролик про гонки»
- «Покажи характеристики Mac»
- «Создай Python проект «Fomkins Demo» на рабочем столе, открой его в VS Code и проверь синтаксис»
- «Запомни, что я изучаю Python»

Navigation reports the request sent to the browser. Opening a search-results page is not the same as selecting or watching a specific result. File and project tools operate within their supported scope.

## Development

```bash
python3 scripts/test.py
node tests/ui-dom-test.js
python3 scripts/check_release.py
```

The Python and DOM tests are offline with mocked external actions. The native app, Metal generation and macOS permissions need real-Mac smoke tests. CI configuration is included but has not been run on GitHub yet. See the [release checklist](docs/RELEASE.md).

## License

MIT for Fomkins AI source. Model weights and third-party packages are separate; see [THIRD_PARTY.md](THIRD_PARTY.md). This is an independent project, not an official OpenAI application.
