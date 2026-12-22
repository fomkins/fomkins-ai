# Publication checklist

Before creating a public GitHub repository:

- [ ] Check the archive: `python3 scripts/check_release.py`. Automated checks are not a guarantee: review all files and their ownership.
- [ ] Run `python3 scripts/test.py` and `node tests/ui-dom-test.js`.
- [ ] On Apple silicon: run the installer in a clean environment, generate a real answer, verify Safari search, file search in a user-selected folder, project scaffolding, queue behavior, cancellation, memory, and Markdown.
- [ ] Verify native window resizing and capture a clean screenshot from a demo chat without names, personal files or history.
- [ ] Verify third-party notices and rights to the app logo; MIT applies to the project's own code.
- [ ] Confirm that the repository contains no weights, local SQLite history, private API keys, personal paths or machine-specific files.
- [ ] Start with a private GitHub repository, preferably without auto-generated README or license; review GitHub Actions results and all staged files before changing visibility.

Run from the extracted source folder, after creating your own **private** GitHub repository:

```bash
git init -b main
git add .
git diff --cached --stat
git diff --cached
git commit -m "Initial Fomkins AI public preview"
```

Copy your actual repository URL from GitHub and use it in place of REPOSITORY_URL:

```bash
git remote add origin REPOSITORY_URL
git push -u origin main
```

Commands do not change visibility. Change visibility in GitHub settings only after checking the uploaded files and passing tests. Never embed credentials in the remote URL. The source archive is not a repository already published on GitHub.
