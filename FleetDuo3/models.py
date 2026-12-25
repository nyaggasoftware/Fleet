"""The two model calls. Each runs in a sandbox that holds only its own login."""
import json, os, stat, time, urllib.parse
import store
from box import sandbox, tool, wipe, Failed

EDIT = {'type': 'object', 'additionalProperties': False, 'required': ['status', 'title', 'summary'], 'properties': {
    'status': {'type': 'string', 'enum': ['changed', 'skip', 'wait']}, 'title': {'type': 'string'}, 'summary': {'type': 'string'}}}
REVIEW = {'type': 'object', 'additionalProperties': False, 'required': ['verdict', 'reasons'], 'properties': {
    'verdict': {'type': 'string', 'enum': ['APPROVE', 'REVISE', 'HOLD']}, 'reasons': {'type': 'string'}}}

class Unavailable(Failed):
    """Codex itself refused to run, usually because its plan ran out. The tested change is still good."""

def _call(db, job, provider, model, fn):
    """The row is written before the call, so a crash still counts against the daily cap."""
    started = time.time()
    id_ = db.execute('insert into calls(job,provider,model,started) values(?,?,?,?)', (job, provider, model, started)).lastrowid
    usage, ok = {}, 0
    try:
        answer = fn(usage)
        ok = 1
        return answer
    finally:
        store.update(db, 'calls', id_, seconds=round(time.time()-started, 1), ok=ok, **usage)

def _plain_file(path, cap=100_000):
    """Read a file a sandbox wrote, refusing links, pipes and devices."""
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode): raise Failed('Codex answer is not a plain file')
        return f.read(cap)

def _fields(answer, schema):
    if not isinstance(answer, dict): raise Failed('Model returned no structured answer')
    for k, spec in schema['properties'].items():
        if not isinstance(answer.get(k), str) or ('enum' in spec and answer[k] not in spec['enum']):
            raise Failed(f'Model answer has a bad "{k}" field')
    return answer

def claude_argv(exe, model, effort, usd, schema=EDIT):
    tools = 'Read,Glob,Grep,Edit,Write' if schema is EDIT else 'Read,Glob,Grep'           # no shell: test output is fed back by the pipeline instead
    return [*exe, '-p', '--output-format', 'json', '--json-schema', json.dumps(schema), '--model', model, '--effort', effort, *(['--max-budget-usd', str(usd)] if usd else []),
            '--restricted', '--strict-mcp-config', '--disable-slash-commands', '--no-session-persistence',
            '--permission-mode', 'dontAsk', '--tools', tools, '--allowedTools', tools,
            '--disallowedTools', 'Read(//cfg/**),Edit(//cfg/**),Write(//cfg/**),Read(//proc/**)']

def gateway(url):
    """A proxy such as CLIProxyAPI. Plain http would show the key to the network, so it only works on this computer."""
    u = urllib.parse.urlsplit(url)
    if '@' in u.netloc or u.query or u.fragment or not u.hostname or not (u.scheme == 'https' or u.scheme == 'http' and u.hostname in ('127.0.0.1', '::1', 'localhost')):
        raise Failed('claude_base_url needs https, or http on 127.0.0.1')
    return url

def gateway_key():
    f = store.CLAUDE_CFG/'gateway-key'
    if f.is_symlink() or not f.is_file(): raise Failed(f'no gateway key. Put it in {f}')
    if f.stat().st_mode & 0o077: raise Failed(f'other users can read the gateway key. Run: chmod 600 {f}')
    key = f.read_bytes().decode(errors='replace').rstrip('\n')      # exactly what $(cat) gives inside the sandbox
    if not key or not all('!' <= c <= '~' for c in key): raise Failed(f'{f} must hold one key and nothing else')
    return key

def edit(db, job, repo, prompt): return _claude(db, job, repo, prompt, EDIT)

def backup_review(db, job, original, prompt):
    """The review Codex could not do. A new session that sees the base commit read-only, like Codex."""
    return _claude(db, job, original, prompt + '\nLook hard for security holes too: injection, leaked credentials, missing permission checks, unsafe file or network access.', REVIEW)

def _claude(db, job, repo, prompt, schema):
    exe, ro = tool('claude')
    model = store.get(db, 'claude_model')
    argv, env = claude_argv(exe, model, store.get(db, 'claude_effort'), store.get(db, 'max_usd_call'), schema), {}
    if url := store.get(db, 'claude_base_url'):
        gateway_key()
        env = {'ANTHROPIC_BASE_URL': gateway(url)}
        # Read inside the sandbox: a key in bwrap's arguments would show in ps.
        argv = ['/bin/sh', '-c', 'k=$(cat /cfg/gateway-key) && [ -n "$k" ] || exit 1; ANTHROPIC_AUTH_TOKEN="$k" exec "$@"', 'sh', *argv]
    def go(usage):
        code, out, err = sandbox(argv, repo, writable=schema is EDIT, net=True, timeout=1800,
            stdin=prompt.encode(), rw=[(store.CLAUDE_CFG, '/cfg')], ro=[*ro, (repo/'.git', '/work/.git')],
            env={'CLAUDE_CONFIG_DIR': '/cfg', 'DISABLE_AUTOUPDATER': '1', 'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC': '1', **env})
        try: obj = json.loads(out)
        except ValueError: raise Failed('Claude failed: ' + (err or out).decode(errors='replace')[-400:])
        if not isinstance(obj, dict): raise Failed('Claude returned an unexpected answer')
        u = obj.get('usage') or {}
        usage.update(input=(u.get('input_tokens') or 0) + (u.get('cache_creation_input_tokens') or 0),
                     cached=u.get('cache_read_input_tokens'), output=u.get('output_tokens'), usd=obj.get('total_cost_usd'))
        if code or obj.get('is_error'): raise Failed('Claude failed: ' + str(obj.get('result') or obj.get('subtype'))[-400:])
        return _fields(obj.get('structured_output'), schema)
    return _call(db, job, 'claude', model, go)

# Codex's plain read-only mode can still read its own login. This profile replaces it and denies /cfg to every command.
CODEX_PROFILE = ['-c', 'default_permissions="review"', '-c', 'permissions.review.filesystem={":root"="read","/cfg"="deny"}']

def codex_argv(exe, model, effort):
    return [*exe, 'exec', '--ephemeral', '--ignore-user-config', '--ignore-rules', '--json', '-m', model, *CODEX_PROFILE,
            '-c', 'approval_policy="never"', '-c', 'web_search="disabled"', '-c', f'model_reasoning_effort="{effort}"', '--output-schema', '/io/schema.json', '-o', '/io/answer.json', '-C', '/work', '-']

def review(db, job, original, io, prompt):
    """original is a checkout of the base commit, so instructions planted in the patch are only ever diff text."""
    exe, ro = tool('codex')
    model = store.get(db, 'codex_model')
    wipe(io); io.mkdir()               # never reuse a folder the sandbox could have planted links in
    (io/'schema.json').write_text(json.dumps(REVIEW))
    def go(usage):
        said = ''
        code, out, err = sandbox(codex_argv(exe, model, store.get(db, 'codex_effort')), original, writable=False, net=True, timeout=1200,
            stdin=prompt.encode(), rw=[(store.CODEX_CFG, '/cfg'), (io, '/io')], ro=ro, env={'CODEX_HOME': '/cfg'})
        for line in out.decode(errors='replace').splitlines():
            try: ev = json.loads(line)
            except ValueError: continue
            if isinstance(ev, dict) and ev.get('type') == 'error': said = str(ev.get('message') or '')      # stderr only has warnings
            if isinstance(ev, dict) and ev.get('type') == 'turn.completed':
                u = ev.get('usage') or {}
                # Preserve raw turn records. Totals below assume per-turn deltas.
                inv=db.execute("select max(id) from calls where job=? and provider='codex'",(job,)).fetchone()[0]
                db.execute('insert into events(inv,payload) values(?,?)',(inv,json.dumps(u)))
                for name,amount in [('input',(u.get('input_tokens') or 0)-(u.get('cached_input_tokens') or 0)),('cached',u.get('cached_input_tokens')),('output',u.get('output_tokens'))]:
                    if amount is not None:usage[name]=usage.get(name,0)+amount
        if code: raise Unavailable('Codex failed: ' + (said or (err or out).decode(errors='replace'))[-400:])
        try: answer = json.loads(_plain_file(io/'answer.json'))
        except (OSError, ValueError): raise Failed('Codex returned no structured answer')
        return _fields(answer, REVIEW)
    return _call(db, job, 'codex', model, go)
