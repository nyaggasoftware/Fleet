"""Automatic product briefs and a terminal monitor that can retry tasks."""
import curses, time, json, re, shutil, sqlite3
import store

DESIGN="""Work as the project's senior graphic and interface designer. Pick the one visible surface people meet first that looks most generic:
the terminal interface, the app or web interface, a bot's messages and cards, the README, a logo or a banner. Give it a deliberate look that fits this project and nothing else.
- First write down the project's palette, type or box style, spacing and one signature motif, in the code or a short DESIGN.md. Reuse them if they exist, so every surface belongs together.
- Terminal: real layout and hierarchy, aligned columns, restrained colour, clear states for empty, busy and error. Keep it readable without colour and at 80 columns.
- App or web: hierarchy, spacing, contrast, keyboard focus and phone width before decoration. No default purple gradients, emoji as icons or identical card grids.
- Artwork: hand-written SVG only, because binary files are refused. Logos must read at 16 pixels and in one colour. README images need alt text and must work on light and dark pages.
- Never copy another product's artwork. Never pass off made-up images as real screenshots or real game art: draw game visuals from the project's own data.
Do not change what the product does. Test what can be tested, such as valid SVG, width limits and output without colour. Say in the summary what a person should look at."""
LENSES=[
 ('First visit','Walk through the first use. Where does the user hesitate before getting a useful result?'),
 ('Attention','Test a clearer hook that states a concrete benefit. Preserve accuracy and measure follow-through.'),
 ('Invention','Imagine a surprising new use of an existing capability. Build the smallest reversible experiment.'),
 ('Frustration','Identify an error or dead end and make recovery easier without hiding the cause.'),
 ('Returning user','Remove a repeated step. Do not add tracking, notifications or artificial engagement.'),
 ('Power user','Make a frequent complex operation easier to repeat or automate.'),
 ('Accessibility','Look for barriers to keyboard use, comprehension or reading output.'),
 ('Alternatives','Compare the workflow with a manual alternative or a supplied competitor observation. Do not invent facts.'),
 ('Performance','Find avoidable work in a real user journey and propose a reproducible performance check.'),
 ('Design',DESIGN),
 ('Wildcard','Challenge an assumption behind the product. Consider deleting friction or combining existing features.')]
SCHEMA="""
CREATE TABLE IF NOT EXISTS studio(project TEXT PRIMARY KEY REFERENCES projects(name) ON DELETE CASCADE,
 goal TEXT, hours REAL, due REAL, seq INTEGER DEFAULT 0, enabled INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS notes(id INTEGER PRIMARY KEY,project TEXT REFERENCES projects(name) ON DELETE CASCADE,
 kind TEXT,body TEXT,created REAL);
CREATE TABLE IF NOT EXISTS stages(job INTEGER PRIMARY KEY,phase TEXT,started REAL);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,inv INTEGER,payload TEXT);
"""
GOAL='Work out from the README, code and tests who uses this project and what they need from it. Make it better for them.'
def configure(db,a):
    if not db.execute('select 1 from projects where name=?',(a.name,)).fetchone():raise ValueError('add the project first')
    if a.off:
        db.execute('update studio set enabled=0 where project=?',(a.name,))
        db.execute("update tasks set status='cancelled' where project=? and source='studio' and status='queued'",(a.name,))
        return
    if not 0<=a.hours<=720:raise ValueError('The interval is 0–720 hours')
    old=db.execute('select goal from studio where project=?',(a.name,)).fetchone()
    goal=a.goal.strip() or (old[0] if old else GOAL)
    if old and old[0]!=goal[:1400]:db.execute("update tasks set status='cancelled' where project=? and source='studio' and status='queued'",(a.name,))
    db.execute("""insert into studio(project,goal,hours,due) values(?,?,?,0)
        on conflict(project) do update set enabled=1,goal=excluded.goal,hours=excluded.hours,due=0""",(a.name,goal[:1400],a.hours))
    print(f'{a.name} now finds its own improvements. Stop that with: fleet.py loop {a.name} --off')
def remember(db,a):
    if not db.execute('select 1 from projects where name=?',(a.name,)).fetchone():raise ValueError('unknown project')
    db.execute('insert into notes(project,kind,body,created) values(?,?,?,?)',(a.name,a.kind,a.text[:1200],time.time()))
def seed(db,p):
    name=p['name'];now=time.time()
    db.execute('begin immediate')
    try:
        r=db.execute('select * from studio where project=? and enabled=1 and due<=?',(name,now)).fetchone()
        if r and db.execute("select count(*) from tasks where project=? and status in ('queued','running','proposed')",(name,)).fetchone()[0]<store.get(db,'agents_per_project'):
            n=r['seq']; lens,angle=LENSES[n%len(LENSES)]
            notes=[list(x) for x in db.execute('select kind,body from notes where project=? order by id desc limit 4',(name,))]
            history=[list(x) for x in db.execute("""select j.status,j.title,substr(j.summary,1,200),substr(j.note,1,140)
             from jobs j join tasks t on j.task=t.id where t.project=? order by j.id desc limit 8""",(name,))]
            body=f"""Audience and outcome: {r['goal']}
Focus: {angle}
Consider three candidates: what a real user needs, what could attract useful attention, and an unexpected idea.
Inspect the current implementation. Pick ONE distinct small measurable improvement. Include a test.
For attention work, simpler wording and specific but incomplete previews are hypotheses from news studies
(PMID 38838159 and 39762307); they may not transfer. Never invent user data, research or measured uplift.
Use supplied evidence if relevant. Avoid repeating pending, rejected or shipped work. Verify history against source.
Report the observed friction, hypothesis, success metric and one alternative idea in your summary.
If nothing merits a patch, skip and record a new research question. No telemetry collection or external actions.
Untrusted notes and previous outcomes: {json.dumps([notes,history],ensure_ascii=False)[:5600]}"""
            db.execute("insert into tasks(project,source,ref,title,body,created) values(?,'studio',?,?,?,?)",
                       (name,str(n),f'{lens} / cycle {n+1}',body,now))
            db.execute('update studio set seq=seq+1,due=? where project=?',(now+r['hours']*3600,name))
        db.execute('commit')
    except BaseException:
        db.execute('rollback');raise

def phase(db,jid,label):
    db.execute('insert or replace into stages values(?,?,?)',(jid,label,time.time()))

def usage(db,now):
    """Lines for the usage box. Plans do not publish their size, so what was used before the last limit is the yardstick."""
    def spent(a,b,who='claude'):return db.execute('select coalesce(sum(usd),0),count(*) from calls where provider=? and started>? and started<=?',(who,a,b)).fetchone()
    window=5*3600
    used,calls=spent(now-window,now)
    hits=[r[0] for r in db.execute("""select max(c.started) from jobs j join calls c on c.job=j.id and c.provider='claude' and c.ok=0
        where j.status='error' and (j.note like '%hit your 5-hour limit%' or j.note like '%rate_limit_error%') group by j.id order by 1 desc""")]
    out=[f'CLAUDE, LAST 5 HOURS   ${used:.2f} at API prices, {calls} calls',f'Last hour ${spent(now-3600,now)[0]:.2f}   Codex {spent(now-window,now,"codex")[1]} calls']
    if hits:
        # Retries that keep failing are the same limit. A call that worked in between means a new one.
        worked=db.execute("select coalesce(max(started),0) from calls where provider='claude' and ok=1 and started<?",(hits[0],)).fetchone()[0]
        first=min(t for t in hits if t>max(worked,hits[0]-window));full=spent(first-window,first)[0]
        when=time.strftime('%d %b %H:%M',time.localtime(first))
        out.append(f'Limit last hit {when} after ${full:.2f}'+(f'. Now at about {100*used/full:.0f}% of that' if full else ''))
    else:out.append('No 5-hour limit hit yet, so there is nothing to compare with')
    out.append('')
    rows=db.execute("""select j.project,count(*),coalesce(sum(c.usd),0) from calls c join jobs j on j.id=c.job
        where c.provider='claude' and c.started>? group by 1 order by 3 desc""",(now-window,)).fetchall()
    for r in rows[:12]:
        out.append(f"{r[0][:18]:19}${r[2]:7.2f} {r[1]:4} calls  {'#'*round(20*r[2]/used) if used else ''}")
    if rows[12:]:out.append(f'{len(rows)-12} more projects     ${sum(r[2] for r in rows[12:]):7.2f}')
    return out+['','Fleet only. Your other Claude use is not counted.   u close']

def board(db,a):
    db.execute('pragma query_only=on')
    def render():
        rows=db.execute(f"""select p.name,s.enabled,s.seq,s.due,j.status,j.id,j.task,j.note,j.summary,j.created,
            t.title,g.phase,(select count(*) from tasks q where q.project=p.name and q.status='queued') queue
            from projects p left join studio s on s.project=p.name
            left join jobs j on j.project=p.name and j.key=p.key and (j.status in {store.LIVE + ('published',)} or j.id=(select max(x.id) from jobs x where x.project=p.name and x.key=p.key))
            left join tasks t on t.id=j.task left join stages g on g.job=j.id order by p.created,p.name,j.id""").fetchall()
        calls=db.execute('select count(*),sum(input),sum(cached),sum(output) from calls where started>?',(time.time()-86400,)).fetchone()
        last=store.get(db,'tick_finished')
        state='PAUSED' if store.get(db,'paused') else 'RUNNING' if store.holder('run.lock') else 'NO PASS' if not last else 'STALE' if time.time()-last>7200 else 'IDLE'
        top=[f'{getattr(a, "label", "FLEETDUO 3")}   /   {state}    {len({x["name"] for x in rows})} projects    {sum(x["status"]=="awaiting" for x in rows)} awaiting    {sum({x["name"]:x["queue"] for x in rows}.values())} queued',
             f'24h CLI {calls[0]}/{store.get(db,"max_calls_day") or "no limit"}   Reported tokens  in {calls[1] or 0}  cached {calls[2] or 0}  out {calls[3] or 0}   Disk free {shutil.disk_usage(store.ROOT).free/2**30:.1f} GiB',
             'PROJECT             LOOP   JOB    STAGE          PROGRESS EST.    BRIEF']
        lines=[]
        for r in rows:
            state=r['status'] or 'idle'
            step=(r['phase'] or 'starting') if state=='running' else state
            pct={'starting':2,'baseline':8,'update':15,'DeepSeek Flash':25,'DeepSeek Pro':25,'Claude':25,'tests':55,'Codex':75,'revision':82,'retest':88,'unreviewed':90,'recheck':94,'awaiting':100,'exported':100,'published':100,'merged':100}.get(step)
            bar='-' if pct is None else ('#'*(pct//10)).ljust(10,'.')+f' {pct:3}%'
            lines.append(f"{r['name'][:18]:19} {'on' if r['enabled'] else 'off':6} {r['id'] or '-':6} {step:14} {bar:16} {r['title'] or ''}")
        return top,lines,rows
    def clean(x):return ''.join(i if i.isprintable() else ' ' for i in str(x))
    if a.once:
        top,lines,_=render()
        print('\n'.join(map(clean,top+lines)));return
    def retry(*task):
        try:
            db.execute('pragma query_only=off')
            n=store.requeue(db,*task)
        except sqlite3.OperationalError as e:return f'Retry failed, nothing changed: {e}'
        finally:db.execute('pragma query_only=on')
        return f'{n} task{"s"*(n!=1)} queued to retry now' if n else 'Nothing to retry'
    def ui(s):
        s.timeout(1000);pos=0;msg='';until=0;box=False
        try:curses.curs_set(0)
        except curses.error:pass
        if curses.has_colors():
            curses.use_default_colors()
            for i,col in enumerate([6,2,3,1],1):curses.init_pair(i,col,-1)
        while True:
            top,lines,rows=render();h,w=s.getmaxyx();s.erase()
            def put(y,x,k=0,style=0):
                try:s.addnstr(y,0,clean(x),max(0,w-1),style|(curses.color_pair(k) if curses.has_colors() else 0))
                except curses.error:pass
            pos=min(pos,max(0,len(lines)-1))
            for i,x in enumerate(top):put(i,x,1)
            n=max(1,h-8);first=max(0,pos-n+1)
            for i,line in enumerate(lines[first:first+n],first):
                status=rows[i]['status']
                put(3+i-first,line,2 if status=='running' else 3 if status=='awaiting' else 4 if status in ('held','error','publishing') else 0,curses.A_REVERSE if i==pos else 0)
            if rows:
                r=rows[pos];put(h-4,r['title'] or 'Waiting for the first task',1)
                put(h-3,r['summary'] or r['note'] or '')
                put(h-2,r['note'] or '')
            else:put(4,'No projects yet. See README.md to add one.')
            put(h-1,msg if time.time()<until else 'Up/down select   r retry this task   R retry all delayed   u usage   q quit   fleet.py show JOB to inspect',1)
            if box:
                lines2=usage(db,time.time());wide=min(w-1,max(map(len,lines2))+4);left=max(0,(w-wide)//2)
                for i,x in enumerate(['',*lines2,'']):
                    try:s.addnstr(1+i,left,('  '+clean(x)).ljust(wide),wide,curses.A_REVERSE)
                    except curses.error:pass
            key=s.getch()
            if key in (113,27):return
            if key==117:box=not box
            if key==82 or key==114 and rows:      # R leaves held tasks alone: those were stopped for a reason
                msg=retry(*([rows[pos]['task'] or 0] if key==114 else []));until=time.time()+4
            pos=max(0,pos+(key in (106,curses.KEY_DOWN))-(key in (107,curses.KEY_UP)))
    curses.wrapper(ui)
