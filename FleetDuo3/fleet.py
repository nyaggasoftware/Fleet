#!/usr/bin/env python3
"""FleetDuo 3: turns product briefs and tasks into tested, reviewed proposals. Codex decides what ships, unless you set auto to pr or off."""
import argparse, json, os, re, shutil, signal, sys, time, urllib.request
from pathlib import Path
import intelligence, models, pipeline, route, store, studio, sqlite3
from box import run, sandbox, tool, wipe, Failed
from github import Repo, signed_in
from gitops import git, text, printable

def fail(msg): raise SystemExit('Error: ' + msg)

def remote_key(url):
    """One identity per remote, however it is spelled."""
    m = re.fullmatch(r'(?:[a-z+]+://)?(?:[^@/]+@)?([^/:]+)(?::\d+)?[/:](.+?)(?:\.git)?/?', url.strip())
    return f'{m[1]}/{m[2]}'.lower() if m and not url.startswith(('/', '.', 'file:')) else url

def add(db, a):
    if not a.ai_ok: fail('add --ai-ok to confirm you may send this code to Anthropic and OpenAI')
    if a.helper and not a.github or a.fork and not a.helper: fail('--helper needs --github, and --fork needs --helper')
    if a.login and not a.github: fail('--login needs --github')
    if bool(a.path) == bool(a.github): fail('give either --path (patches only) or --github owner/repo')
    if a.github:
        api = Repo(a.login or store.get(db, 'login'), a.github, dict(fork=a.fork) if a.helper else None)
        path, key = None, remote_key(api.url)
    else:
        path = str(Path(a.path).expanduser().resolve())
        if text(path, 'rev-parse', '--show-toplevel') != path: fail('--path must be a repository root')
        text(path, 'rev-parse', 'HEAD')
        origin = text(path, 'config', '--get', 'remote.origin.url', ok=(0, 1))
        key = remote_key(origin) if origin else path
    mounts = []
    for spec in a.ro:
        host, _, inside = spec.partition(':')
        host = str(Path(host).expanduser().resolve())
        if not Path(host).exists(): fail(f'{host} does not exist')
        if Path(host) in (Path.home(), *Path.home().parents) or store.ROOT.is_relative_to(host) or Path(host).is_relative_to(store.ROOT):
            fail(f'{host} is too broad to share with test code')
        if inside and (inside.startswith('/') or '..' in Path(inside).parts or Path(inside) == Path('.')): fail('the part after ":" must be a path inside the repository')
        mounts.append((host, str(Path(inside)) if inside else ''))
    if db.execute('select 1 from projects where key=? or name=?', (key, a.name)).fetchone(): fail('that name or remote is already added')
    db.execute('insert into projects values(?,?,?,?,?,?,?)', (a.name, path, a.github, key, a.test, json.dumps(mounts), time.time()))
    if a.helper: db.execute('insert into helpers values(?,?)', (a.name, a.fork))
    if a.github: db.execute('insert into accounts(project,agent,login) values(?,1,?)', (a.name, api.login))
    how = dict(push='opens PRs from branches', fork='opens PRs from a fork in your account', patch='saves patches for you to hand over')
    print(f'Added {a.name} ({key})' + (f'. As a helper it never merges and {how[api.access]}.' if a.helper else ''))
    if not (a.helper or a.tasks_only): studio.configure(db, argparse.Namespace(name=a.name, goal='', hours=0, off=False))      # never unasked on other people's projects

def account(db, a):
    """Choose which signed-in GitHub account an agent works as."""
    p = project(db, a.name)
    if not p['github']: fail('a local project has no GitHub account')
    now = pipeline.accounts(db, a.name)
    if a.agent is None:
        for n, login in enumerate(now, 1): print(f"agent {n}  {login}{'  (main: reads issues and merges)' if n == 1 else ''}")
        return print('Signed in:', ', '.join(signed_in()), f'\nTo choose:  fleet.py account {a.name} AGENT')
    if not 1 <= a.agent <= len(now): fail(f'agent must be 1 to {len(now)}. Raise agents_per_project for more')
    if a.agent == 1 and (a.off or a.fork): fail('agent 1 needs an account, and its fork right is set by add --helper --fork')
    if not (a.login or a.off):
        names = signed_in()
        for n, login in enumerate(names, 1): print(f'{n}. {login}')
        try: a.login = names[int(input(f'Account for agent {a.agent}: ')) - 1]
        except (EOFError, ValueError, IndexError): fail('choose a number from the list')
    api = None if a.off else Repo(a.login, p['github'], pipeline.is_helper(db, a.name) if a.agent == 1 else dict(fork=a.fork))
    db.execute('begin immediate')
    try:
        if a.off: db.execute('delete from accounts where project=? and agent=?', (a.name, a.agent))
        else: db.execute('insert or replace into accounts values(?,?,?,?)', (a.name, a.agent, api.login, a.fork))
        left = {*pipeline.accounts(db, a.name)}
        for j in db.execute(f"select id,login from jobs where project=? and status in {store.LIVE + ('published',)}", (a.name,)):
            if j['login'] not in left: fail(f"job {j['id']} still belongs to {j['login']}. Finish or reject it first")
        db.execute('commit')
    except BaseException:
        db.execute('rollback'); raise
    how = dict(push='opens PRs from branches', fork='opens PRs from its own fork', patch='can only save patches. Add --fork to allow a fork')
    print(f'Agent {a.agent} now shares the account of agent 1' if a.off else f'Agent {a.agent} works as {api.login} and {how[api.access]}')

def project(db, name):
    return db.execute('select * from projects where name=?', (name,)).fetchone() or fail(f'no project {name}')

def job(db, id_, *states):
    j = db.execute('select * from jobs where id=?', (id_,)).fetchone() or fail(f'no job {id_}')
    if states and j['status'] not in states: fail(f"job {id_} is {j['status']}")
    return j

def ago(t): return 'never' if not t else f'{(time.time()-t)/60:.0f} min ago'

def status(db, a):
    pid, last = store.holder('run.lock'), store.get(db, 'tick_finished')
    health = f'running now (pid {pid})' if pid else 'STALE: no completed pass in 2 hours' if not last or time.time()-last > 7200 else 'ok'
    print(f"Runner: {health}. Last pass finished {ago(last)}.{'  PAUSED' if store.get(db, 'paused') else ''}{'  LOW EFFORT' if store.get(db, 'low_effort') == 'on' else ''}")
    have, n = route.shares(db)
    print(f"Who wrote the last {n} jobs: " + ', '.join(f'{e} {have[e]:.0f}% (target {w}%)' for e, w in route.targets(db).items()))
    print(f"CLI invocations in 24h: {pipeline.used(db)}/{store.get(db, 'max_calls_day') or 'no limit'}   Free disk: {shutil.disk_usage(store.ROOT).free/2**30:.1f} GiB\n")
    for p in db.execute('select * from projects order by name'):
        n = db.execute("select count(*) n from tasks where project=? and status='queued'", (p['name'],)).fetchone()['n']
        rows = db.execute(f"select * from jobs where project=? and (status in {store.LIVE + ('published',)} or id=(select max(id) from jobs where project=?)) order by id", (p['name'],)*2).fetchall()
        print(f"{p['name'][:20]:20} {p['github'] or 'patches only':28} queued {n:2}   " + ('\n'+' '*62).join(f"job {j['id']} {j['status']}{' as ' + j['login'] if j['login'] else ''}: {j['note'][:60]}" for j in rows))
    for j in db.execute("select * from jobs where status in ('awaiting','publishing')"):
        print(f"\nReview job {j['id']} ({j['project']}): {j['title']}\n  fleet.py show {j['id']}")

def show(db, a):
    j = job(db, a.job)
    for k in ('project', 'login', 'status', 'note', 'base', 'sha', 'branch', 'pr', 'title', 'summary', 'review'): print(f'{k:8} {j[k]}')
    for attempt, editor, reason in db.execute('select attempt,editor,reason from edit_log where job=? order by attempt',(a.job,)):
        print('Editor',attempt,editor,reason)
    print('\nTests\n' + j['tests'])
    f = store.JOBS/str(a.job)/'change.patch'
    if f.exists(): print('\nPatch\n' + printable(f.read_bytes()))
    if j['status'] in ('awaiting', 'publishing'):
        print(f"\nTo accept:  fleet.py {'approve' if j['github'] else 'export'} {j['id']} {j['sha'][:12]}{'' if j['github'] else ' FILE.patch'}\nTo refuse:  fleet.py reject {j['id']} \"why\"")
    elif j['status'] == 'unreviewed': print(f"\nTo refuse:  fleet.py reject {j['id']} \"why\"")

def terminal(db,j,state,task_state,**fields):
    db.execute('begin immediate')
    try:
        store.update(db,'jobs',j['id'],status=state,**fields)
        store.update(db,'tasks',j['task'],status=task_state,note=fields.get('note',''))
        db.execute('commit')
    except BaseException:
        db.execute('rollback')
        raise

def reconcile(db,a):
    """Record an existing PR after a crash, or release a confirmed absent publication."""
    with store.Lock('publish.lock'):
        j=job(db,a.job,'publishing')
        if j['sha']!=a.sha:fail('give full SHA from show')
        api=pipeline.connect(db,j['project'],j['github'],j['login']); api.writable(j['target'])
        prs=api.api(f"repos/{api.name}/pulls?state=all&head={api.target.split('/')[0]}:{j['branch']}")
        head=api.head(j['branch'])
        if prs:
            if len(prs)!=1 or prs[0]['head']['sha']!=j['sha'] or prs[0]['base']['ref']!=api.default or prs[0]['head']['repo']['full_name'].lower()!=api.target.lower():
                fail('remote PR differs; inspect manually')
            terminal(db,j,'published','done',pr=prs[0]['html_url'],note='Recovered PR')
            print(prs[0]['html_url'])
        elif head:
            fail('Branch exists. Inspect on GitHub and resume approve or clean up manually before reconciling.')
        else:
            store.update(db,'jobs',j['id'],status='awaiting',target='',note='No remote branch or PR found')
            print('Returned to awaiting')

def approve(db, a):
    """The only code path that writes to GitHub. Safe to run again after any failure."""
    with store.Lock('publish.lock'):
        j = job(db, a.job, 'awaiting', 'publishing')
        if not j['github']: fail('local project: use export')
        if len(a.sha) < 7 or not j['sha'].startswith(a.sha): fail('that is not the commit you were shown')
        p = project(db, j['project'])
        if p['key'] != j['key'] or p['github'] != j['github']: fail('the project now points somewhere else')
        bare = store.JOBS/str(j['id'])/'pub.git'
        if text(bare, 'rev-parse', 'refs/heads/'+j['branch']) != j['sha'] or text(bare, 'rev-parse', j['sha']+'^') != j['base']:
            fail('stored commit does not match the reviewed one')
        api = pipeline.connect(db, j['project'], j['github'], j['login'])
        task=db.execute('select * from tasks where id=?',(j['task'],)).fetchone()
        if task and task['source']=='issue' and not any(str(i['number'])==task['ref'] for i in api.issues()):
            fail('Issue closed or label removed. Reconcile any partial publication.')
        if api.head() != j['base'] and not a.stale_ok:
            fail('the default branch has moved since this was tested. Use reject --again to redo it, or pass --stale-ok')
        if not api.writable(j['target']):
            out = store.ROOT/'handoff'/f"{j['project'].replace('/', '_')}-{j['id']}.patch"; out.parent.mkdir(exist_ok=True)
            out.write_bytes((store.JOBS/str(j['id'])/'change.patch').read_bytes())
            terminal(db, j, 'exported', 'done', note=f'No write access. Hand this patch to the maintainer: {out}')
            wipe(store.JOBS/str(j['id']))
            return print(out)
        store.update(db, 'jobs', j['id'], status='publishing', target=api.target)          # recorded before anything leaves this machine
        api.push(bare, j['branch'], j['sha'])
        t = db.execute('select * from tasks where id=?', (j['task'],)).fetchone()
        refs = f"\n\nRefs #{t['ref']}" if t and t['source'] == 'issue' else ''
        auto = getattr(a, 'auto', False)
        last = db.execute('select provider from calls where job=? and ok=1 order by id desc limit 1', (j['id'],)).fetchone()      # an approval is always the last call
        reviewer = 'Claude' if last and last['provider'] == 'claude' else 'Codex'
        url = api.open_pr(j['branch'], j['title'], f"{j['summary']}{refs}\n\n**Automated by FleetDuo.** {reviewer} reviewed this change. "
            f"The project's test command passed on a clean checkout of {j['sha'][:12]}, based on {j['base'][:12]}. {'Published automatically after that review.' if auto else 'A person approved publication.'}\n\n**{reviewer} review:** {j['review']}", draft=not auto)
        terminal(db,j,'published','done',pr=url,note='PR opened')
        wipe(store.JOBS/str(j['id']))
        print(url)

def export(db, a):
    with store.Lock('publish.lock'): _export(db,a)
def _export(db,a):
    j = job(db, a.job, 'awaiting')
    if len(a.sha) < 7 or not j['sha'].startswith(a.sha): fail('that is not the commit you were shown')
    if j['github']: fail('GitHub project: use approve')
    out = Path(a.file).expanduser()
    with open(out, 'xb') as f: f.write((store.JOBS/str(j['id'])/'change.patch').read_bytes())
    terminal(db,j,'exported','done',note=f'Exported to {out}')
    wipe(store.JOBS/str(j['id']))
    print(f"Wrote {out}. On commit {j['base'][:12]}:  git apply --check {out.name} && git apply {out.name}")

def reject(db, a):
    with store.Lock('publish.lock'):              # cannot race a running approve
        j=job(db,a.job,'awaiting','unreviewed')
        terminal(db,j,'rejected','queued' if a.again else 'held',note=a.why)
        wipe(store.JOBS/str(j['id']))


def land(db, j):
    """Fast-forward a local project to its approved commit. Git refuses if that would overwrite local changes."""
    with store.Lock('publish.lock'):
        j = job(db, j['id'], 'awaiting')
        path = project(db, j['project'])['path']
        if text(path, 'rev-parse', 'HEAD') not in (j['base'], j['sha']): fail('the project has moved since this was tested')
        git(path, 'fetch', '-q', '--no-tags', str(store.JOBS/str(j['id'])/'pub.git'), 'refs/heads/' + j['branch'])
        git(path, 'merge', '-q', '--ff-only', j['sha'])
        terminal(db, j, 'merged', 'done', note='Committed to the local project')
        wipe(store.JOBS/str(j['id']))

def autopilot(db, say=print):
    """Ship what Codex approved: a local commit, or a PR that is merged once GitHub reports it clean."""
    setting = store.get(db, 'auto')
    if setting == 'off': return
    for j in db.execute("select * from jobs where status in ('awaiting','publishing','published') order by id").fetchall():
        if store.get(db, 'paused'): return
        auto = 'pr' if pipeline.is_helper(db, j['project']) else setting       # only a maintainer may merge
        try:
            if j['status'] == 'published':
                # CI needs a moment to register, and until then GitHub can call an unchecked PR clean
                if auto != 'merge' or time.time() - j['updated'] < 120: continue
                api = pipeline.connect(db, j['project'], j['github'])
                if api.head() != j['base']:          # the combined result was never tested
                    if api.pr_state(j['pr']) != 'open': continue      # settled by someone else, the next pass records it
                    if not pipeline.retryable(db, j): say(f"{j['project']}: {j['pr']} needs you, the target branch keeps moving"); continue
                    pipeline.carry_on(db, j)
                    pipeline.redo(db, j, api, 'closed')
                    say(f"{j['project']} job {j['id']}: target moved, closed the PR to redo it"); continue
                why = api.merge(j['pr'], j['sha'])
                if why: say(f"{j['project']}: {j['pr']} not merged yet ({why})"); continue
                store.update(db, 'jobs', j['id'], status='merged')
            elif j['github'] and auto == 'merge' and db.execute("""select 1 from jobs where key=? and id<>?
                    and (status='published' or status='publishing' and (id<? or ?='awaiting'))""", (j['key'], j['id'], j['id'], j['status'])).fetchone():
                continue                             # one PR at a time, since each merge moves the base of the rest. Of several interrupted ones the oldest resumes
            elif j['github']: approve(db, argparse.Namespace(job=j['id'], sha=j['sha'], auto=True,
                                                               stale_ok=j['status'] == 'publishing'))     # its branch may already be out
            elif auto == 'merge': land(db, j)
            else: continue
            say(f"{j['project']} job {j['id']}: shipped")
        except SystemExit as e:
            if isinstance(e.code, int): raise           # SIGTERM, not a refusal
            say(f"{j['project']} job {j['id']}: {e.code}")
            if job(db, j['id'])['status'] == 'awaiting':     # stale: redo it
                pipeline.carry_on(db, j)
                reject(db, argparse.Namespace(job=j['id'], why=str(e.code)[:300], again=pipeline.retryable(db, j)))
        except (RuntimeError, OSError) as e: say(f"{j['project']} job {j['id']}: {printable(str(e), 300)}")

def advance(db):
    started = pipeline.tick(db, between=lambda: autopilot(db))
    autopilot(db)
    return started

def idle(db, seconds):
    """Waits that long, or until a job ends or more work is ready."""
    look = lambda: db.execute("""select (select count(*) from jobs where status in ('running','unreviewed','awaiting','publishing')),
        (select count(*) from tasks where status='queued' and next_at<=?)""", (time.time(),)).fetchone()
    jobs, ready = look()
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        time.sleep(min(5, max(0, until - time.monotonic())))
        now = look()
        if now[0] < jobs or now[1] > ready: return
        jobs, ready = now

def loop_forever(db, a):
    with store.Lock('loop.lock'):
        while True:
            started = 0
            try: started = advance(db)
            except (RuntimeError, OSError, sqlite3.Error) as e: print(printable(str(e), 300))
            sys.stdout.flush()
            idle(db, 5 if started else 300)       # idle passes still poll GitHub, which has an hourly limit

def usage(db, a):
    print(f"{'job':>4} {'result':16} {'provider':8}   CLI  input  cached  output   USD est.")
    for r in db.execute("""select c.job, j.status, c.provider, count(*) n, sum(input) i, sum(cached) k, sum(output) o, sum(usd) u
                           from calls c left join jobs j on j.id=c.job group by c.job, c.provider order by c.job desc limit 60"""):
        print(f"{r['job']:4} {r['status'] or '?':16} {r['provider']:8} {r['n']:5} {r['i'] or 0:6} {r['k'] or 0:7} {r['o'] or 0:7}   {'' if r['u'] is None else round(r['u'], 3)}")
    totals=dict(db.execute('select status,count(*) from jobs group by status'))
    print('Outcomes',totals)
    for r in db.execute('''select provider,model,kind,count(*),sum(result="ok"),sum(tokens)
                           from api_requests where started>? group by provider,model,kind''',(time.time()-86400,)):
        print(*r[:3], '24h API attempts', r[3], 'successful', r[4], 'reported tokens', r[5])
    print('CLI invocations, not HTTP requests. Tokens estimated from CLI logs. Missing fields may display as zero. USD excludes unreported use.')

def stop(db, a):
    store.put(db, 'paused', True)
    pid = store.holder('run.lock')
    if pid:
        os.kill(pid, signal.SIGTERM)
        for _ in range(100):
            if not store.holder('run.lock'): break
            time.sleep(.1)
        else: fail('runner did not stop within 10 seconds')
    print('Stopped and paused. fleet.py resume to continue.')

def units(db, a):
    q = lambda s: '"' + str(s).replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%').replace('$', '$$') + '"'
    d = Path(a.dir).expanduser(); d.mkdir(parents=True, exist_ok=True)
    (d/'fleetduo3.service').write_text(f"""[Unit]
Description=FleetDuo nonstop runner

[Service]
Restart=always
RestartSec=60
Environment={q('PATH=' + os.environ['PATH']).replace('$$', '$')} {q('FLEET_HOME=' + str(store.ROOT)).replace('$$', '$')}
ExecStart={q(sys.executable)} {q(Path(__file__).resolve())} run
KillMode=control-group
MemoryMax=75%
TasksMax=4000

[Install]
WantedBy=default.target
""")
    print(f'Wrote the unit to {d}. To start:\n  systemctl --user daemon-reload\n  systemctl --user enable --now fleetduo3.service\n  loginctl enable-linger "$USER"   # keep running after logout')

def doctor(db, a):
    bad = 0
    def check(name, fn):
        nonlocal bad
        try: print(f'ok    {name}: {fn()}')
        except Exception as e: bad += 1; print(f'FAIL  {name}: {printable(str(e), 300)}')
    tmp = store.JOBS/'doctor'; wipe(tmp); tmp.mkdir()
    def version(name, least):
        exe, ro = tool(name)
        code, out, err = sandbox([*exe, '--version'], tmp, writable=False, ro=ro, timeout=60)
        out, found = out.decode(), re.search(rb'(\d+)\.(\d+)\.(\d+)', out)
        if code or not found: raise Failed('does not start: ' + (err.decode(errors='replace') or out).strip()[:250])
        got = tuple(map(int, found.groups()))
        if got < least: raise Failed(f'{out.strip()}, need {".".join(map(str, least))} or newer')
        return out.strip()
    def isolated():
        probe = 'test ! -e "$1" && test -z "$SSH_AUTH_SOCK$GH_TOKEN" && ! (exec 3<>/dev/tcp/1.1.1.1/443) 2>/dev/null'
        if sandbox(['bash', '-c', probe, '_', str(store.ROOT)], tmp, writable=False, timeout=30)[0]: raise Failed('sandbox is leaking')
        return 'no state directory, no credentials, no network'
    def nested():
        exe, ro = tool('codex')
        (store.CODEX_CFG/'canary').write_text('x')
        def cat(f): return sandbox([*exe, 'sandbox', *models.CODEX_PROFILE, '--', 'cat', f], tmp, writable=False, rw=[(store.CODEX_CFG, '/cfg')],
                                   ro=ro, env={'CODEX_HOME': '/cfg'}, timeout=60)
        code, _, err = cat('/etc/passwd')
        if code: raise Failed('Codex cannot start its own sandbox inside ours: ' + err.decode(errors='replace')[-200:])
        if cat('/cfg/canary')[0] == 0: raise Failed('review commands can read the Codex login')
        return 'works, and cannot read the Codex login'
    def login(f, how):
        if not f.exists(): raise Failed('not signed in. Run: ' + how)
        return 'signed in'
    check('sandbox', isolated)
    check('git', lambda: text('/', '--version'))
    check('claude', lambda: version('claude', (2, 1, 248)))
    check('codex', lambda: version('codex', (0, 179, 0)))
    check('codex inner sandbox', nested)
    def through(url):
        req = urllib.request.Request(models.gateway(url).rstrip('/') + '/v1/models', headers={'Authorization': 'Bearer ' + models.gateway_key()})
        class Stay(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a): return None      # a redirect would carry the key to another host
        with urllib.request.build_opener(urllib.request.ProxyHandler({}), Stay).open(req, timeout=15) as r:
            try: ok = isinstance(json.loads(r.read(5_000_000))['data'], list)
            except (ValueError, KeyError, TypeError): ok = False
        if not ok: raise Failed(url + ' did not answer like an Anthropic API')
        return url + ' lists its models'
    if url := store.get(db, 'claude_base_url'): check('claude gateway', lambda: through(url))
    else: check('claude login', lambda: login(store.CLAUDE_CFG/'.credentials.json', f'CLAUDE_CONFIG_DIR={store.CLAUDE_CFG} claude'))
    check('codex login', lambda: login(store.CODEX_CFG/'auth.json', f'CODEX_HOME={store.CODEX_CFG} codex login'))
    for p in db.execute('select * from projects where github is not null').fetchall():
        for who in dict.fromkeys(pipeline.accounts(db, p['name'])):
            check(p['github'], lambda: (lambda r: f'{r.access} access as {r.login}')(pipeline.connect(db, p['name'], p['github'], who)))
    wipe(tmp)
    if bad: raise SystemExit(1)

def setting(db, a):
    if a.key not in store.DEFAULTS: fail('settings: ' + ', '.join(store.DEFAULTS))
    if a.key == 'auto' and a.value not in ('merge', 'pr', 'off'): fail('auto is merge, pr or off')
    if a.key in ('share_flash', 'share_pro'):
        both = dict(share_flash=store.get(db, 'share_flash'), share_pro=store.get(db, 'share_pro')); both[a.key] = int(a.value)
        if min(both.values()) < 0 or sum(both.values()) > 100: fail('share_flash and share_pro are percentages that add up to 100 at most')
    if a.key == 'backup_review' and a.value not in ('on', 'off'): fail('backup_review is on or off')
    if a.key == 'low_effort' and a.value not in ('on', 'off'): fail('low_effort is on or off')
    if a.key == 'claude_base_url' and a.value: models.gateway(a.value)
    if a.key == 'login':      # only for projects added from now on
        db.execute('insert or ignore into accounts(project,agent,login) select name,1,? from projects where github is not null', (store.get(db, 'login'),))
    store.put(db, a.key, type(store.DEFAULTS[a.key])(a.value))

def new_task(db, a):
    project(db, a.name)
    a.text = a.text.strip() or fail('the task text is empty')
    print('Task', db.execute("insert into tasks(project,source,title,body,created) values(?,'you',?,?,?)",
                             (a.name, a.text.splitlines()[0][:200], a.text, time.time())).lastrowid)

def retry(db, a):
    if not store.requeue(db, a.task, cancelled=True):
        fail('no waiting or held task with that number')

def remove(db, a):
    p = project(db, a.name)
    if db.execute(f"select 1 from jobs where project=? and status in {store.LIVE}", (a.name,)).fetchone(): fail('finish, reject or stop its live job first')
    db.execute('delete from projects where name=?', (a.name,))

def tasks(db, a):
    for t in db.execute('select * from tasks order by id desc limit 50'):
        print(f"{t['id']:4} {t['project'][:18]:18} {t['status']:10} {t['source']:6} {t['title'][:50]:50} {t['note'][:60]}")

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(required=True, metavar='command')
    def cmd(name, fn, help, *args):
        s = sub.add_parser(name, help=help); s.set_defaults(fn=fn)
        for names, kw in args: s.add_argument(*names, **kw)
    A = lambda *n, **k: (n, k)
    cmd('loop',studio.configure,'let a project find its own improvements, with an optional goal',A('name'),A('goal',nargs='?',default=''),A('--hours',type=float,default=0),A('--off',action='store_true'))
    cmd('intelligence', intelligence.settings, 'show or replace optional provider settings for one project',
        A('name'), A('--topic', help='public question for DeepSeek web research'),
        A('--source', action='append', default=[], help='tracked file for DeepSeek drafting (repeatable)'),
        A('--implement', action='store_true', help='let DeepSeek implement routine changes in selected files'),
        A('--check-research', action='store_true', help='send only public findings and topic to Gemini for critique'),
        A('--check', action='store_true', help='let Gemini check each DeepSeek draft (sends it to Google)'),
        A('--requests', type=int, default=12, help='total extra API requests per 24 hours'),
        A('--off', action='store_true'))
    cmd('note',studio.remember,'add product evidence',A('name'),A('kind',choices=['research','feedback','idea','metric']),A('text'))
    cmd('brain',studio.board,'live dashboard with retry keys',A('--once',action='store_true'))
    cmd('reconcile',reconcile,'check interrupted publication',A('job',type=int),A('sha'))
    cmd('doctor', doctor, 'check tools, logins and isolation')
    cmd('set', setting, 'change a setting', A('key'), A('value'))
    cmd('add', add, 'add a project', A('name'), A('--path'), A('--github'), A('--helper', action='store_true'), A('--fork', action='store_true'), A('--login', help='GitHub account, if not the default'), A('--tasks-only', action='store_true', help='only work on tasks and labelled issues'), A('--test', required=True),
        A('--ro', action='append', default=[], metavar='HOST[:REPO_PATH]', help='share a dependency folder with tests, read-only'), A('--ai-ok', action='store_true'))
    cmd('account', account, 'choose the GitHub account of each agent', A('name'), A('agent', type=int, nargs='?'), A('login', nargs='?'),
        A('--fork', action='store_true', help='allow a fork in that account'), A('--off', action='store_true', help='share the account of agent 1 again'))
    cmd('remove', remove, 'forget a project', A('name'))
    cmd('task', new_task, 'queue a task', A('name'), A('text'))
    cmd('tasks', tasks, 'list tasks')
    cmd('retry', retry, 'queue a held task again', A('task', type=int))
    cmd('tick', lambda db, a: advance(db), 'do one pass now')
    cmd('run', loop_forever, 'work nonstop until stopped')
    cmd('status', status, 'overview')
    cmd('show', show, 'inspect a job and its patch', A('job', type=int))
    cmd('approve', approve, 'publish a job as a draft PR by hand', A('job', type=int), A('sha'), A('--stale-ok', action='store_true'))
    cmd('export', export, 'save a local job as a patch', A('job', type=int), A('sha'), A('file'))
    cmd('reject', reject, 'refuse a job', A('job', type=int), A('why'), A('--again', action='store_true'))
    cmd('usage', usage, 'calls and tokens per job')
    cmd('pause', lambda db, a: store.put(db, 'paused', True), 'stop before the next model call')
    cmd('resume', lambda db, a: store.put(db, 'paused', False), 'undo pause or stop')
    cmd('stop', stop, 'pause and kill the running job')
    cmd('units', units, 'write the systemd user unit', A('--dir', default='~/.config/systemd/user'))
    a = ap.parse_args(argv)
    def term(*_): raise SystemExit(143)
    signal.signal(signal.SIGTERM, term)
    try: a.fn(store.connect(), a)
    except (Failed, RuntimeError, OSError, ValueError,sqlite3.Error) as e: fail(printable(str(e), 500))

if __name__ == '__main__': main()
