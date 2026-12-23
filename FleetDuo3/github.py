"""The only module that touches a GitHub token. Used on the host, never inside a sandbox."""
import json, os, re
import store
from box import run, Failed
from gitops import git, text

BASE = 'https://github.com/'

def _env(token=None):
    keep = {k: os.environ[k] for k in ('PATH', 'HOME', 'XDG_CONFIG_HOME', 'DBUS_SESSION_BUS_ADDRESS', 'XDG_RUNTIME_DIR') if k in os.environ}
    keep.update(GH_HOST='github.com', GH_PROMPT_DISABLED='1', NO_COLOR='1')
    if token: keep['GH_TOKEN'] = token
    return keep

def gh(token, *args, body=None):
    code, out, err = run(['gh', *args], '/', _env(token), 120, json.dumps(body).encode() if body is not None else b'', disk=store.ROOT)
    if code:
        raise Failed(f"gh {' '.join(args[:2])} failed: {err.decode(errors='replace').strip()[-300:]}")
    return out.decode().strip()

def signed_in():
    """Accounts gh holds a login for. Fleet never changes which one is active."""
    return [a['login'] for a in json.loads(gh(None, 'auth', 'status', '--json', 'hosts'))['hosts'].get('github.com', [])]

class Repo:
    def __init__(self, login, name, helper=None):
        """helper is None for a project you maintain, else {'fork': may a fork be made in your account}."""
        if not re.fullmatch(r'[A-Za-z0-9-]+', login or ''): raise Failed('Run: fleet.py set login YOUR_GITHUB_LOGIN')
        if not re.fullmatch(r'[A-Za-z0-9-]+/[A-Za-z0-9_.-]+', name) or name.endswith('/..') or name.endswith('/.'):
            raise Failed('Repository must be owner/repo')
        self.name, self.url = name, BASE + name + '.git'
        self.token = gh(None, 'auth', 'token', '--hostname', 'github.com', '--user', login)
        who = self.api('user')
        if who['login'].lower() != login.lower(): raise Failed('GitHub account mismatch')
        info = self.api('repos/' + name)
        if info['full_name'].lower() != name.lower(): raise Failed(f"Repository moved to {info['full_name']}")
        push, self.helper = info.get('permissions', {}).get('push'), helper is not None
        if not (push or self.helper): raise Failed('This login cannot push to ' + name)
        self.access = 'push' if push else 'fork' if helper['fork'] and info.get('allow_forking', True) else 'patch'
        self.login, self.private, self.target = who['login'], bool(info.get('private')), name
        self.default = info['default_branch']
        self.how = next((m for m, k in (('merge', 'allow_merge_commit'), ('squash', 'allow_squash_merge')) if info.get(k)), 'rebase')
        self.author = (who['login'], f"{int(who['id'])}+{who['login']}@users.noreply.github.com")
    def api(self, path, body=None, method='POST'):
        extra = ('--method', method, '--input', '-') if body is not None else ()
        return json.loads(gh(self.token, 'api', path, *extra, body=body))
    def git(self, cwd, *args, **kw):
        return text(cwd, *args, extra={'GH_TOKEN': self.token, 'GH_HOST': 'github.com', 'GH_PROMPT_DISABLED': '1'},
                    pre=('-c', 'credential.helper=', '-c', 'credential.helper=!gh auth git-credential'), **kw)
    def writable(self, target=''):
        """Settle where this account may push, making the fork if allowed. False means nowhere.
        target is where an earlier attempt already went: use that or refuse."""
        if target:
            if self.access != 'push' and (target == self.name or self.access == 'patch'): raise Failed(f'{self.login} may no longer publish to {target}')
            self.access = 'push' if target == self.name else 'fork'
        if self.access == 'fork':
            try: f = self.api(f'repos/{self.name}/forks', {})
            except Failed as e:
                if not target and re.search(r'HTTP 40[34]', str(e)) and 'rate limit' not in str(e): return False
                raise
            if not f.get('fork') or f['owner']['login'].lower() != self.login.lower() or f['parent']['full_name'].lower() != self.name.lower() \
                    or bool(f.get('private')) != self.private: raise Failed(f"{f['full_name']} is not a matching fork in your account")
            if target not in ('', f['full_name']): raise Failed(f'The earlier attempt went to {target}')
            self.target = f['full_name']
            self.head(self.default)         # a new fork takes a moment. Failing here leaves the job unpublished, to try again
        return self.access != 'patch'
    def head(self, branch=None):
        out = self.git('/', 'ls-remote', BASE + self.target + '.git' if branch else self.url, 'refs/heads/' + (branch or self.default))
        return out.split()[0] if out else ''
    def clone(self, dest):
        self.git('/', 'clone', '-q', '--single-branch', '--branch', self.default, self.url, str(dest))
    def pages(self, path):
        for n in range(1, 21):
            rows = self.api(f'{path}&per_page=100&page={n}')
            yield from rows
            if len(rows) < 100: return
        raise Failed('More than 2000 open items')
    def issues(self, label='fleetduo'):
        return [r for r in self.pages(f'repos/{self.name}/issues?state=open&labels={label}') if 'pull_request' not in r]
    def open_prs(self, logins):
        """This Fleet's own open PRs, and the titles of all of them so that nobody repeats the work."""
        rows = list(self.pages(f'repos/{self.name}/pulls?state=open'))
        def mine(r):
            if r['user']['login'].lower() in logins: return True
            return not self.helper and (r['head'].get('repo') or {}).get('full_name', '').lower() == self.name.lower()
        return [r['html_url'] for r in rows if r['head']['ref'].startswith('fleetduo/') and mine(r)], [r['title'] for r in rows[:30]]
    def can_write(self, login):
        # shortcut: GitHub hides permissions from accounts without push access, so there membership has to do
        if self.access != 'push': return True
        try: return self.api(f'repos/{self.name}/collaborators/{login}/permission')['permission'] in ('admin', 'write')
        except Failed as e:
            if 'HTTP 404' in str(e): return False
            raise
    def change_request(self, url):
        """The latest verdict of each person who can write to the project. Returns the text of all that ask for changes, with their line comments, or ''."""
        last, pr = {}, f"repos/{self.name}/pulls/{int(url.rsplit('/', 1)[1])}"
        for r in self.pages(pr + '/reviews?'):
            if r['author_association'] in ('OWNER', 'MEMBER', 'COLLABORATOR') and r['state'] in ('APPROVED', 'CHANGES_REQUESTED', 'DISMISSED'):
                last[r['user']['login']] = r
        asks = {r['id']: r['body'] or 'Changes requested' for r in last.values() if r['state'] == 'CHANGES_REQUESTED' and self.can_write(r['user']['login'])}
        lines = [f"{c['path']}:{c.get('line') or c.get('original_line') or ''} {c['body']}" for c in self.pages(pr + '/comments?') if c['pull_request_review_id'] in asks] if asks else []
        return '\n'.join([*asks.values(), *lines])
    def push(self, bare, branch, sha):
        """Safe to repeat. Never forces and never overwrites."""
        there = self.head(branch)
        if there == sha: return
        if there: raise Failed(f'Remote branch {branch} exists with a different commit')
        self.git(bare, 'push', '-q', BASE + self.target + '.git', f'{sha}:refs/heads/{branch}')
    def open_pr(self, branch, title, body, draft=True):
        """Safe to repeat: reuses the PR if an earlier attempt got that far."""
        full = f"{self.target.split('/')[0]}:{branch}"
        found = self.api(f'repos/{self.name}/pulls?state=all&head={full}')
        if found: return found[0]['html_url']
        return self.api(f'repos/{self.name}/pulls', dict(title=title, body=body, head=branch if self.target == self.name else full, base=self.default, draft=draft))['html_url']
    def merge(self, url, sha):
        """Merge that exact commit if GitHub reports checks passed and no conflict. Returns the state that stopped it, or ''."""
        path = f"repos/{self.name}/pulls/{int(url.rsplit('/', 1)[1])}"
        pr = self.api(path)
        if pr['base']['ref'] != self.default: return 'it now targets ' + pr['base']['ref']
        state = pr.get('mergeable_state')
        if state != 'clean': return state or 'unknown'
        self.api(path + '/merge', dict(sha=sha, merge_method=self.how), 'PUT')
        return ''
    def close(self, url):
        self.api(f"repos/{self.name}/pulls/{int(url.rsplit('/', 1)[1])}", dict(state='closed'), 'PATCH')
    def pr_state(self, url):
        r = self.api(f"repos/{self.name}/pulls/{int(url.rsplit('/', 1)[1])}")
        return 'merged' if r.get('merged_at') else r['state']
