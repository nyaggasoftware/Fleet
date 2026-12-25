"""All state, in one SQLite file. A flock, not a status field, says who is alive."""
import fcntl, json, os, sqlite3, time
from pathlib import Path

os.umask(0o077)
ROOT = Path(os.environ.get('FLEET_HOME', '~/.local/state/fleetduo3')).expanduser().resolve()
JOBS, CLAUDE_CFG, CODEX_CFG = ROOT/'jobs', ROOT/'claude', ROOT/'codex'
LIVE = ('running', 'unreviewed', 'awaiting', 'publishing')      # each one occupies an agent
DEFAULTS = dict(login='', claude_model='opus', claude_effort='medium', codex_model='gpt-6.3-astra', codex_effort='medium',
                max_calls_day=0, max_usd_call=0.0,      # 0 means no limit
                jobs_per_tick=30, low_effort='off', claude_base_url='',
                # share_ is the percent of new jobs each DeepSeek model should write. Claude writes the rest.
                share_flash=50, share_pro=10, deepseek_flash_model='deepseek-flash', deepseek_pro_model='deepseek-v4-pro', agents_per_project=3, auto='merge', backup_review='off', min_free_gb=5.0, test_minutes=10, tests_at_once=0)
SCHEMA = """
create table if not exists projects(name text primary key, path text, github text, key text unique not null,
  test text not null, ro text not null default '[]', created real not null);
create table if not exists tasks(id integer primary key autoincrement, project text not null references projects(name) on delete cascade,
  source text not null, ref text, title text not null, body text not null, status text not null default 'queued',
  tries integer not null default 0, next_at real not null default 0, note text not null default '', created real not null,
  unique(project, source, ref));
create table if not exists jobs(id integer primary key autoincrement, task integer not null, project text not null, key text not null,
  github text not null, base text not null, sha text not null default '', branch text not null, status text not null,
  title text not null default '', summary text not null default '', review text not null default '',
  tests text not null default '', note text not null default '', pr text not null default '',
  created real not null, updated real not null);
drop index if exists one_live;
create unique index if not exists one_per_task on jobs(task) where status in ('running','unreviewed','awaiting','publishing');
create table if not exists helpers(project text primary key references projects(name) on delete cascade, fork integer not null);
create table if not exists accounts(project text not null references projects(name) on delete cascade, agent integer not null,
  login text not null, fork integer not null default 0, primary key(project, agent));
create table if not exists carry(task integer primary key, patch blob not null, ready integer not null default 0);
create table if not exists calls(id integer primary key, job integer not null, provider text not null, model text not null,
  started real not null, seconds real, ok integer, input integer, cached integer, output integer, usd real);
create table if not exists baselines(key text, base text, cmd text, ok integer, tail text, primary key(key, base, cmd));
create table if not exists meta(k text primary key, v text not null);
"""

def requeue(db, task=None, cancelled=False):
    """One task, or every task waiting out a delay. One transaction, so a task cancelled or held meanwhile stays that way."""
    where, arg = ("status='queued' and next_at>?", time.time()) if task is None else (f"id=? and status in ('queued','held','skipped'{",'cancelled'" if cancelled else ''})", task)
    db.execute('begin immediate')
    try:
        db.execute(f'delete from baselines where ok=0 and key in (select key from projects where name in (select project from tasks where {where}))', (arg,))
        n = db.execute(f"update tasks set status='queued',tries=0,next_at=0 where {where}", (arg,)).rowcount
        db.execute('commit')
        return n
    except BaseException:
        db.execute('rollback'); raise

def connect():
    for d in (ROOT, JOBS, CLAUDE_CFG, CODEX_CFG):
        d.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(ROOT/'fleet.db', timeout=20, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute('pragma journal_mode=wal')
    db.execute('pragma foreign_keys=on')
    import studio, intelligence
    db.executescript(SCHEMA+studio.SCHEMA+intelligence.SCHEMA)
    if 'login' not in [c['name'] for c in db.execute('pragma table_info(jobs)')]:
        db.execute('begin immediate')
        if 'login' not in [c['name'] for c in db.execute('pragma table_info(jobs)')]:      # another process may have won
            db.execute("alter table jobs add column login text not null default ''")
            db.execute("alter table jobs add column target text not null default ''")      # where a publication went, so a retry goes there too
            db.execute("update jobs set login=? where github<>''", (get(db, 'login'),))
            db.execute("update jobs set target=github where status='publishing'")
        db.execute('commit')
    return db

def get(db, k):
    row = db.execute('select v from meta where k=?', (k,)).fetchone()
    return json.loads(row['v']) if row else DEFAULTS.get(k)

def put(db, k, v):
    db.execute('insert into meta values(?,?) on conflict(k) do update set v=excluded.v', (k, json.dumps(v)))

def update(db, table, id_, **kw):
    if table == 'jobs':
        kw['updated'] = time.time()
    db.execute(f"update {table} set {','.join(k+'=?' for k in kw)} where id=?", (*kw.values(), id_))

class Lock:
    """Exclusive lock file. The kernel releases it if the holder dies."""
    def __init__(self, name): self.path = ROOT/name
    def __enter__(self):
        ROOT.mkdir(parents=True, exist_ok=True)
        self.f = open(self.path, 'a+')
        try:
            fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.f.close()
            raise RuntimeError(f'{self.path.name} is held by another FleetDuo process')
        self.f.seek(0); self.f.truncate(); self.f.write(str(os.getpid())); self.f.flush()
        return self
    def __exit__(self, *_): self.f.close()

def holder(name):
    """PID of the process holding a lock, or None. A stale PID is never returned."""
    try:
        with open(ROOT/name, 'r+') as f:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return None
            except BlockingIOError:
                return int(f.read() or 0) or None
    except FileNotFoundError:
        return None
