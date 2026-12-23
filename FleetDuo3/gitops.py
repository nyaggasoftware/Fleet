"""Git on the host, with user and system config off. Jobs move around as commits, never as loose files."""
import os, re
from fnmatch import fnmatch
from pathlib import Path
import store
from box import run, Failed

MAX_DIFF, MAX_FILES = 60_000, 20
BLOCKED_DIRS = {'.github', '.gitlab', '.circleci', '.claude', '.codex', '.cursor', '.vscode', '.idea', '.husky', '.git'}
BLOCKED = ('agents*.md', 'claude*.md', '.git*', '.gitlab-ci*', 'jenkinsfile*', 'azure-pipelines*', '.env*', '*.pem', '*.key',
           'id_rsa*', 'id_ed25519*', 'dockerfile*', 'docker-compose*', 'compose.y*ml', 'package.json', 'package-lock.json',
           'pnpm-lock.yaml', 'yarn.lock', 'bun.lock*', '.npmrc', 'cargo.toml', 'cargo.lock', 'build.rs', 'go.mod', 'go.sum',
           'requirements*.txt', 'pyproject.toml', 'setup.py', 'setup.cfg', 'poetry.lock', 'uv.lock', 'gemfile*', '.pre-commit*')
SECRET = re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY|\b(?:gh[pousr]_|github_pat_)[A-Za-z0-9_]{20,}|\bsk-[A-Za-z0-9_-]{32,}'
                    r'|\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}|\bAKIA[A-Z0-9]{16}\b|\bxox[abprs]-[A-Za-z0-9-]{20,}')
HIDDEN = re.compile('[\u202a-\u202e\u2066-\u2069\u200b-\u200f\ufeff]')      # bidi and zero-width tricks

class Hold(Exception):
    """A decision, not a crash: stop this job and tell the human why."""

def git(cwd, *args, ok=(0,), extra=None, pre=()):
    env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': '/nonexistent', 'LC_ALL': 'C', 'GIT_CONFIG_GLOBAL': '/dev/null',
           'GIT_CONFIG_NOSYSTEM': '1', 'GIT_TERMINAL_PROMPT': '0', 'GIT_NO_REPLACE_OBJECTS': '1', **(extra or {})}
    code, out, err = run(['git', '-c', 'core.hooksPath=/dev/null', '-c', 'core.fsmonitor=false', '-c', 'core.quotePath=false',
                          *pre, *args], str(cwd), env, 300, disk=store.ROOT)
    if code not in ok:
        raise Failed(f"git {args[0]} failed: {err.decode(errors='replace').strip()[-400:]}")
    return out

def text(cwd, *args, **kw):
    return git(cwd, *args, **kw).decode(errors='replace').strip()

def snapshot(repo, base, branch, message, author):
    """Commit everything the editor changed. Returns the new sha, or None if nothing changed."""
    for d, dirs, files in os.walk(repo):
        if Path(d) == Path(repo): dirs.remove('.git')
        if any(n.lower() == '.git' for n in dirs + files):
            raise Hold('Editor created a nested .git')
    status = git(repo, 'status', '--porcelain=v1', '-z', '--ignored=matching', '--untracked-files=all').decode(errors='replace')
    ignored = [s[3:] for s in status.split('\0') if s.startswith('!! ')]
    if ignored:       # tests could see these files but the commit would not contain them
        raise Hold('Editor created files that .gitignore hides: ' + ', '.join(ignored[:5]))
    git(repo, 'switch', '-q', '-C', branch)
    git(repo, 'reset', '-q', '--soft', base)
    git(repo, 'add', '-A')
    if git(repo, 'diff', '--cached', '--raw', base) == b'':
        return None
    git(repo, 'commit', '-q', '--no-gpg-sign', '-m', message, pre=('-c', 'user.name='+author[0], '-c', 'user.email='+author[1]))
    return text(repo, 'rev-parse', 'HEAD')

def escaping_link(repo):
    """First symlink that leads out of the checkout, where a model's sandbox keeps its login."""
    root = Path(repo).resolve()
    for d, dirs, files in os.walk(root):
        for n in dirs + files:
            p = Path(d, n)
            if p.is_symlink() and not Path(os.path.realpath(p)).is_relative_to(root): return str(p.relative_to(root))

def patch(repo, base, sha):
    """Exact bytes, so CRLF and non-UTF-8 files survive."""
    return git(repo, 'diff', '--binary', '--full-index', '--no-ext-diff', '--no-textconv', '--no-renames', '--no-color', base, sha)

def policy(repo, base, sha):
    """Rules enforced in code, not requested in a prompt. Returns the diff bytes."""
    raw = git(repo, 'diff-tree', '-r', '--raw', '-z', '--no-renames', base, sha).decode(errors='replace').split('\0')
    rows = list(zip(raw[0::2], raw[1::2]))
    if len(rows) > MAX_FILES: raise Hold(f'Touches {len(rows)} files (limit {MAX_FILES})')
    for meta, path in rows:
        old, new = meta[1:].split()[:2]
        if new in ('120000', '160000'): raise Hold(f'Symlink or submodule: {path}')
        if new == '100755' and old != '100755' or old == '100755' and new == '100644': raise Hold(f'Changes executable bit: {path}')
        parts = Path(path.lower()).parts
        if BLOCKED_DIRS & set(parts) or any(fnmatch(parts[-1], b) for b in BLOCKED):
            raise Hold(f'Protected path: {path}')
        if HIDDEN.search(path) or any(ord(c) < 32 for c in path): raise Hold('Unprintable file name')
    if any(l.startswith(b'-\t-\t') for l in git(repo, 'diff', '--numstat', '--no-renames', base, sha).splitlines()):
        raise Hold('Binary change')
    diff = patch(repo, base, sha)
    if len(diff) > MAX_DIFF: raise Hold(f'Diff is {len(diff)} bytes (limit {MAX_DIFF})')
    added = '\n'.join(l[1:] for l in diff.decode(errors='replace').split('\n') if l.startswith('+'))
    if SECRET.search(added): raise Hold('Looks like it adds a credential')
    if HIDDEN.search(added): raise Hold('Adds invisible or text-direction characters')
    return diff

def printable(data, cap=None):
    """Safe for a terminal or a prompt: no escape sequences, carriage returns made visible."""
    s = data.decode('utf-8', 'backslashreplace') if isinstance(data, bytes) else str(data)
    s = ''.join(c if c in '\n\t' or c.isprintable() else f'\\x{ord(c):02x}' for c in s)
    return s if cap is None or len(s) <= cap else '[...]\n' + s[-cap:]
