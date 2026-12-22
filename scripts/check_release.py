"""Conservative source-tree check. Not a substitute for manual review."""
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
ROOT_FILES = {'.gitignore', 'LICENSE', 'README.md', 'THIRD_PARTY.md', 'SECURITY.md',
              'CHANGELOG.md', 'requirements-macos.txt', 'install.sh'}
ROOT_DIRS = {'core', 'macos', 'ui', 'scripts', 'tests', 'docs', '.github'}
EXTENSIONS = {'.py', '.swift', '.js', '.css', '.html', '.md', '.yml', '.yaml'}
ASSETS = {'ui/Fomkins.icns', 'ui/Fomkins.png'}
PATTERNS = [
    re.compile(r'\bgh[pousr]_[A-Za-z0-9]{20,}\b'),
    re.compile(r'\bgithub_pat_[A-Za-z0-9_]{40,}\b'),
    re.compile(r'\bAKIA[A-Z0-9]{16}\b'),
    re.compile(r'\bsk-[A-Za-z0-9_-]{30,}\b'),
    re.compile(r'-----BEGIN (?:OPENSSH |RSA |EC )?PRIVATE KEY-----'),
    re.compile(r'/Users/[A-Za-z0-9_.-]+/'),
]
def check():
    issues = []
    for path in sorted(ROOT.rglob('*')):
        rel = path.relative_to(ROOT)
        if rel.parts[0] == '.git':
            continue
        if path.is_symlink():
            issues.append(f'Unexpected symlink: {rel}')
            continue
        if path.is_dir():
            if rel.parts[0] not in ROOT_DIRS or any(
                p.startswith('.') and p != '.github' or p == '__pycache__' for p in rel.parts
            ):
                issues.append(f'Unexpected directory: {rel}')
            continue
        allowed = (len(rel.parts) == 1 and path.name in ROOT_FILES or
                   len(rel.parts) > 1 and rel.parts[0] in ROOT_DIRS and
                   (path.suffix in EXTENSIONS or rel.as_posix() in ASSETS))
        if not allowed or path.stat().st_size > 2_000_000:
            issues.append(f'Unexpected file or size: {rel}')
            continue
        if rel.as_posix() not in ASSETS:
            try: content = path.read_text(encoding='utf-8')
            except UnicodeError:
                issues.append(f'Non-text source: {rel}')
                continue
            if any(pattern.search(content) for pattern in PATTERNS):
                issues.append(f'Possible secret or personal path: {rel}')
    for name in ROOT_FILES:
        if not (ROOT / name).is_file():
            issues.append(f'Missing root file: {name}')
    if issues:
        print('\n'.join(issues), file=sys.stderr)
        return 1
    print('Release source check passed. Manual review remains necessary.')
    return 0

if __name__ == '__main__':
    sys.exit(check())
