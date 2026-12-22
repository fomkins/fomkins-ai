# Changelog

## 18.0.0-beta.1 — local test candidate

- Reorganized core and native sources around responsibilities. Existing SQLite names remain compatible.
- Added deterministic Finder shortcuts, common Russian aliases, targeted keyboard-layout recovery and reviewed fallback plans.
- Added bounded multi-file Python generation, explicit task-manager template, syntax checks and VS Code handoff.
- Reduced repeat prompt tokenization on overflow. Same output budget, sampler and model. Actual speed needs a Mac benchmark.
- Added upgrade from 17.2 or 17.3, history snapshot and desktop link switching. No automatic publication.


## 17.3.0-beta.1 — Public Preview

- Separate, non-overwriting source installer and isolated app runtime.
- MIT license, English and Russian documentation, offline regression suite and CI configuration.
- Pinned public MLX model download or non-copying reuse of existing compatible weights.
- Benchmark for independently measuring two Apple silicon Macs.
- Removed the former experimental Docker execution route; fixed-template projects and static syntax checks remain. Added a public conservative loop detector in place of the unavailable private helper.
- Known limits: no actual macOS install, model or native layout tested in this build environment; no multi-Mac inference service yet. No old chats automatically imported.
