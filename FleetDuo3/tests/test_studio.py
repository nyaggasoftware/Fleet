"""Integration tests with real Git and SQLite. No real model, sandbox, or network."""
import unittest,shutil,json
from types import SimpleNamespace
from unittest.mock import patch,MagicMock
import test_all as t
import fleet,store,studio,models,pipeline,intelligence,route

class Product(t.Case):
    def setUp(self):
        super().setUp()
        self.project(self.repo(),task=None)
        self.cli('loop','p','Help players find their best round','--hours','6')
    def test_retry_keys(self):
        later=t.time.time()+9999
        for i,state in enumerate(['queued','queued','held','proposed'],901):
            self.db.execute("insert into tasks(id,project,source,title,body,created,status,tries,next_at) values(?,'p','you','x','x',0,?,2,?)",(i,state,later))
        self.db.execute("insert into jobs(task,project,key,github,base,branch,status,created,updated) select 903,name,key,'','b','b','held',0,0 from projects")
        def press(*keys):
            s=MagicMock();s.getmaxyx.return_value=(24,100);s.getch.side_effect=[*map(ord,keys),ord('q')]
            with patch.object(studio.curses,'wrapper',lambda ui:ui(s)),patch.object(studio.curses,'curs_set'),patch.object(studio.curses,'has_colors',return_value=False):
                studio.board(self.db,SimpleNamespace(once=False))
            self.assertEqual(self.db.execute('pragma query_only').fetchone()[0],1)
            self.db.execute('pragma query_only=off')
            return [(r['status'],r['tries'],r['next_at']==0) for r in self.db.execute('select * from tasks where id>900 order by id')]
        wait,ready=('queued',2,False),('queued',0,True)
        self.assertEqual(press('j'),[wait,wait,('held',2,False),('proposed',2,False)])
        self.assertEqual(press('R'),[ready,ready,('held',2,False),('proposed',2,False)])
        self.assertEqual(press('r'),[ready,ready,ready,('proposed',2,False)])
        self.db.execute("insert into baselines select key,'b','c',0,'' from projects")
        failed=lambda:self.db.execute('select count(*) from baselines').fetchone()[0]
        self.assertEqual((store.requeue(self.db,904),failed()),(0,1))      # not retryable, so its project's failed baseline stays
        self.assertEqual((store.requeue(self.db,901),failed()),(1,0))
        self.db.execute("update tasks set status='cancelled' where id=903")
        self.assertEqual(press('r')[2][0],'cancelled');self.cli('retry',903);self.assertEqual(press()[2][0],'queued')
    def test_usage_box(self):
        now=1_800_000_000
        self.assertIn('nothing to compare',studio.usage(self.db,now)[2])
        def job(i,note='',p='p'):self.db.execute("insert into jobs(id,task,project,key,github,base,branch,status,note,created,updated) values(?,1,?,'p','','b','b','error',?,0,0)",(i,p,note))
        def call(i,ago,usd,ok=1,who='claude'):self.db.execute('insert into calls(job,provider,model,started,usd,ok) values(?,?,?,?,?,?)',(i,who,'m',now-ago,usd,ok))
        limit="Claude failed: You've hit your 5-hour limit"
        job(1,limit);call(1,60000,99);call(1,45000,0,0)       # an older limit
        job(2,limit);call(2,40000,8);call(2,30000,0,0)        # paid work, then the limit, in one job
        job(3,limit);call(3,29000,0,0)                        # a retry against the same limit
        job(4);call(4,7200,3);call(4,100,1);call(4,100,None,who='codex')
        text='\n'.join(studio.usage(self.db,now))
        for part in ('$4.00 at API prices, 2 calls','Last hour $1.00   Codex 1 calls','after $8.00. Now at about 50%','####'):self.assertIn(part,text)
        job(5,limit);call(5,50,0,0)                           # a new limit soon after work that succeeded
        self.assertIn('after $4.00. Now at about 100%','\n'.join(studio.usage(self.db,now)))
        with patch.object(self,'db',store.connect()):
            self.db.execute('delete from calls');self.db.execute('delete from jobs')
            job(1,limit);call(1,90000,12);call(1,86500,0,0)
            job(2,'Claude failed: (429) rate_limit_error');call(2,60,0,0)      # a day later, through a proxy, with nothing in between
            self.assertNotIn('$12.00','\n'.join(studio.usage(self.db,now)));self.db.close()
        for i in range(6,20):job(i,p='q'+str(i));call(i,10,1)
        self.assertIn('3 more projects     $   2.00','\n'.join(studio.usage(self.db,now)))
    def test_lenses_and_history(self):
        self.cli('note','p','feedback','Playback freezes on first load.')
        with patch.object(pipeline,'sandbox',return_value=(0,b'',b'')),patch.object(models,'edit',return_value=dict(status='skip',title='none',summary='Measure wait time')) as edit:
            self.tick();self.tick()
            self.assertEqual(edit.call_count,1)
            self.assertIn('Playback freezes',edit.call_args.args[-1])
            self.db.execute('update studio set due=0')
            self.tick()
            prompt=edit.call_args.args[-1]
            self.assertIn('Attention',prompt);self.assertIn('Measure wait time',prompt)
            self.cli('loop','p','--off');self.tick()
            self.assertEqual(edit.call_count,2)
    def test_queued_tasks_first(self):
        self.cli('task','p','Manual')
        studio.seed(self.db,self.db.execute('select * from projects').fetchone())
        self.assertEqual(self.task()['source'],'you')
    def test_priority_across_projects(self):
        self.project(self.repo(), name='q', task=None)
        self.cli('loop', 'q', 'Improve first run')
        self.db.execute("insert into jobs(task,project,key,github,base,branch,status,created,updated) values(1,'p','p','','a','b','skipped',1,1)")
        self.cli('task','p','Urgent')
        with patch.object(pipeline,'run_task') as run:
            self.tick()
            self.assertEqual(run.call_args.args[2]['title'], 'Urgent')

    def test_issue_before_discovery_but_after_manual(self):
        self.project(self.repo(), name='q', task=None)
        self.db.execute("insert into tasks(project,source,title,body,created) values('q','issue','Bug','',0)")
        with patch.object(pipeline,'run_task') as run:
            self.tick()
            self.assertEqual(run.call_args.args[2]['source'], 'issue')
            self.cli('task','q','Urgent')
            self.tick()
            self.assertEqual(run.call_args.args[2]['source'], 'you')

    def test_no_discovery_when_budget_exhausted(self):
        store.put(self.db, 'max_calls_day', 1)
        self.tick()
        self.assertIsNone(self.task())

    def test_patch(self):
        def edit(db,j,repo,prompt):
            (repo/'app.py').write_text('x = 42\n')
            return dict(status='changed',title='Improve',summary='New')
        with patch.object(pipeline,'sandbox',return_value=(0,b'',b'')),patch.object(models,'edit',edit),patch.object(models,'review',return_value=dict(verdict='APPROVE',reasons='OK')):
            self.tick();j=self.job()
            self.assertEqual(j['status'],'awaiting')
            self.assertIn('First visit',self.cli('brain','--once'))
            self.db.execute('update studio set due=0')
            self.tick();self.assertEqual(j['id'],self.job()['id'])
            out=t.TMP/'studio.patch'
            self.cli('export',j['id'],j['sha'],out)
            self.assertIn(b'+x = 42',out.read_bytes())
    def test_new_project_improves_itself_without_a_goal_or_task(self):
        self.cli('remove','p');self.cli('add','n','--path',self.repo(),'--test','true','--ai-ok')
        studio.seed(self.db,self.db.execute('select * from projects').fetchone())
        self.assertIn(studio.GOAL,self.task()['body']);self.assertEqual(self.task()['status'],'queued')
        goal=lambda:self.db.execute('select goal,hours,enabled from studio').fetchone()[:]
        self.cli('loop','n','Help players');self.assertEqual(self.task()['status'],'cancelled');self.cli('loop','n','--off');self.cli('loop','n','--hours','6');self.assertEqual(goal(),('Help players',6,1))
    def test_twenty(self):
        for i in range(19):
            self.db.execute('insert into projects values(?,?,?,?,?,?,?)',(str(i),'demo',None,str(i),'true','[]',i))
            self.cli('loop',i,'Improve')
        for r in self.db.execute('select * from projects').fetchall():
            studio.seed(self.db,r);studio.seed(self.db,r)
        self.assertEqual(self.db.execute('select count(*) from tasks').fetchone()[0],20)
    def test_low_effort_mode_lowers_the_agent_limit(self):
        repo=self.repo()
        for i in range(31):
            self.db.execute('insert into projects values(?,?,?,?,?,?,?)',('p'+str(i),str(repo),None,'p'+str(i),'true','[]',i));self.cli('task','p'+str(i),'Fix')
        self.db.execute("delete from meta where k in ('jobs_per_tick','max_calls_day')")
        started=[]
        class Worker:
            def __init__(self,**k):pass
            def start(self):started.append(1)
        def count(mode):
            started.clear();self.cli('set','low_effort',mode)
            with patch.object(pipeline.multiprocessing,'get_context',return_value=type('C',(),dict(Process=Worker))):
                pipeline._start(self.db,lambda *_:None,[])
            self.db.execute('delete from jobs');self.db.execute("update tasks set status='queued'")
            return len(started)
        self.assertEqual((store.get(self.db,'low_effort'),count('on'),count('off')),('off',8,30))
        self.cli('set','jobs_per_tick',5);self.assertEqual(count('on'),5)
        with self.assertRaises(SystemExit):self.cli('set','low_effort','maybe')
    def test_event_accounting(self):
        def fake(*a,**kw):
            (kw['rw'][1][0]/'answer.json').write_text(json.dumps(dict(verdict='HOLD',reasons='test')))
            return 0,(b'{"type":"turn.completed","usage":{"input_tokens":7,"cached_input_tokens":3,"output_tokens":2}}\n'*2),b''
        with patch.object(models,'sandbox',fake),patch.object(models,'tool',return_value=(['demo'],[])):
            models.review(self.db,42,t.TMP,t.TMP/'io','test')
        self.assertEqual(tuple(self.db.execute('select input,cached,output from calls').fetchone()),(8,6,4))
        self.assertEqual(self.db.execute('select count(*) from events').fetchone()[0],2)
    def test_claude_defaults_to_opus_at_medium_effort(self):
        with patch.object(models,'sandbox',return_value=(1,b'{}',b'')) as box,patch.object(models,'tool',return_value=(['claude'],[])):
            with self.assertRaises(models.Failed):models.edit(self.db,1,t.TMP,'x')
        argv=box.call_args.args[0]
        self.assertEqual([argv[argv.index(f)+1] for f in ('--model','--effort')],['opus','medium'])
        self.assertFalse({'--max-budget-usd','--max-turns'}&set(argv))
    def test_claude_gateway(self):
        for bad in ('http://example.com','ftp://127.0.0.1','https://u:p@example.com','https://:p@example.com','localhost:8317'):
            with self.assertRaises(SystemExit):self.cli('set','claude_base_url',bad)
        self.cli('set','claude_base_url','http://127.0.0.1:8317')
        key=store.CLAUDE_CFG/'gateway-key'
        with patch.object(models,'sandbox',return_value=(1,b'{}',b'')) as box,patch.object(models,'tool',return_value=(['claude'],[])):
            def refused(why):
                with self.assertRaisesRegex(models.Failed,why):models.edit(self.db,1,t.TMP,'x')
            refused('no gateway key')
            key.write_text('sk-secret\n');key.chmod(0o644);refused('chmod 600')
            box.assert_not_called()
            key.chmod(0o600);refused('Claude failed')
            self.assertEqual(box.call_args.kwargs['env']['ANTHROPIC_BASE_URL'],'http://127.0.0.1:8317')
            self.assertIn('gateway-key',box.call_args.args[0][2]);self.assertNotIn('sk-secret',str(box.call_args))
            self.cli('set','claude_base_url','');refused('Claude failed')
            self.assertEqual(box.call_args.args[0][0],'claude');self.assertNotIn('ANTHROPIC_BASE_URL',box.call_args.kwargs['env'])
    def test_gateway_key_reaches_only_the_gateway(self):
        import http.server,threading
        seen,mode=[],['ok']
        class Proxy(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path,self.headers['Authorization']))
                self.send_response(302 if mode[0]=='redirect' else 200)
                if mode[0]=='redirect':self.send_header('Location','/elsewhere')
                self.end_headers();self.wfile.write(b'{"data":[]}' if mode[0]=='ok' else b'<html>')
            def log_message(self,*a):pass
        server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Proxy);threading.Thread(target=server.serve_forever,daemon=True).start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        self.cli('set','claude_base_url',f'http://127.0.0.1:{server.server_port}')
        key=store.CLAUDE_CFG/'gateway-key';key.write_text('sk-secret');key.chmod(0o600)
        def doctor():
            out=t.io.StringIO()
            with t.contextlib.redirect_stdout(out):
                try:fleet.main(['doctor'])
                except SystemExit:pass
            return next(l for l in out.getvalue().splitlines() if 'claude gateway' in l)
        self.assertTrue(doctor().startswith('ok'))
        for mode[0] in ('html','redirect'):self.assertTrue(doctor().startswith('FAIL'))
        self.assertEqual(seen,[('/v1/models','Bearer sk-secret')]*3)
        with patch.object(models,'sandbox',return_value=(1,b'{}',b'')) as box,patch.object(models,'tool',return_value=(['claude'],[])):
            with self.assertRaises(models.Failed):models.edit(self.db,1,t.TMP,'x')
            script=box.call_args.args[0][2]
            for bad in ('sk-secret\r\n','two keys',''):
                key.write_bytes(bad.encode())
                with self.assertRaisesRegex(models.Failed,'one key'):models.edit(self.db,1,t.TMP,'x')
            key.write_text('sk-secret\n')
            got=t.subprocess.run(['/bin/sh','-c',script.replace('/cfg/gateway-key',str(key)),'sh','printenv','ANTHROPIC_AUTH_TOKEN'],capture_output=True,text=True)
            self.assertEqual(got.stdout,'sk-secret\n')
            key.rename(key.with_name('real'));key.symlink_to(key.with_name('real'))
            with self.assertRaisesRegex(models.Failed,'no gateway key'):models.edit(self.db,1,t.TMP,'x')
        self.assertNotEqual(t.subprocess.run(['/bin/sh','-c',script.replace('/cfg/gateway-key','/nonexistent'),'sh','true'],stderr=t.subprocess.DEVNULL).returncode,0)
    def test_rollback(self):
        with patch.object(pipeline,'sandbox',return_value=(0,b'',b'')),patch.object(models,'edit',return_value=dict(status='skip',title='none',summary='skip')):
            self.tick()
        j=self.job()
        real=store.update
        def crash(db,table,*args,**kw):
            if table=='tasks':raise OSError('injected crash')
            return real(db,table,*args,**kw)
        with patch.object(store,'update',crash),self.assertRaises(OSError):
            fleet.terminal(self.db,j,'published','done')
        self.assertEqual(self.job()['status'],'skipped')
    def test_publishing_lock(self):
        with patch.object(pipeline,'sandbox',return_value=(0,b'',b'')),patch.object(models,'edit',return_value=dict(status='skip',title='none',summary='skip')):
            self.tick()
        j=self.job();store.update(self.db,'jobs',j['id'],status='publishing')
        with self.assertRaises(SystemExit):self.cli('reject',j['id'],'stop')
        self.assertEqual(self.job()['status'],'publishing')

class Intelligence(t.Case):
    def setUp(self):
        super().setUp()
        self.repo_path = self.repo()
        self.project(self.repo_path,task=None)
        self.cli('loop','p','Private project goal')
        self.env = patch.dict(t.os.environ, GEMINI_API_KEY='dummy-google', DEEPSEEK_API_KEY='dummy-deep')
        self.env.start()
        self.addCleanup(self.env.stop)
        self.calls = []
        self.cli('intelligence','p','--topic','public question','--source','app.py','--check')
        self.config = self.db.execute('select * from intelligence').fetchone()

    def direct_job(self, replies, verdict='APPROVE', fail=False):
        self.cli('intelligence','p','--source','app.py','--implement')
        tests = [(True,''), (not fail, 'failure'), (True,'')]
        with patch.object(intelligence,'generate',side_effect=[('ok',r,100) for r in replies]), \
             patch.object(pipeline,'test',side_effect=tests), patch.object(models,'edit') as claude, \
             patch.object(models,'review',return_value=dict(verdict=verdict,reasons='Reviewed')) as review:
            self.tick()
        claude.assert_not_called()
        self.assertEqual(review.call_count,1)
        return review.call_args.args[-1]

    def replacement(self, before, after):
        return json.dumps(dict(title='Fix',summary='Test change',edits=[
            dict(path='app.py',old='x = '+str(before),new='x = '+str(after))]))

    def test_deepseek_only_then_codex(self):
        prompt = self.direct_job([self.replacement(0,42)])
        self.assertEqual(self.job()['status'],'awaiting')
        self.assertIn('+x = 42', prompt)
        self.assertIn('Editor 1 DeepSeek', self.cli('show',self.job()['id']))

    def test_deepseek_correction(self):
        prompt = self.direct_job([self.replacement(0,1),self.replacement(1,2)],fail=True)
        self.assertIn('+x = 2',prompt)
        self.assertEqual(self.job()['status'],'awaiting')

    def run_with(self, replies, tests, verdicts, claude=()):
        """Simulated providers. Returns the DeepSeek models and prompts, the Claude prompts, and the editors logged."""
        self.cli('intelligence','p','--source','app.py','--implement')
        asked,edits,claude=[],[],list(claude)
        def generate(kind,model,key,prompt):asked.append((model,prompt));return 'ok',replies.pop(0),100
        def edit(db,job,repo,prompt):edits.append(prompt);(repo/'app.py').write_text(claude.pop(0));return dict(status='changed',title='C',summary='c')
        with patch.object(intelligence,'generate',generate),patch.object(models,'edit',edit), \
             patch.object(pipeline,'test',side_effect=[(True,''),*tests]), \
             patch.object(models,'review',side_effect=[dict(verdict=v,reasons='Handle negatives') for v in verdicts]):
            self.tick()
        return asked,edits,[tuple(r) for r in self.db.execute('select attempt,editor from edit_log where job=? order by attempt',(self.job()['id'],))]

    def test_a_second_failure_moves_to_a_stronger_model(self):
        asked,edits,log=self.run_with([self.replacement(0,1),self.replacement(1,2),self.replacement(2,3)],[(False,'secret log line')]*2+[(True,'')],['APPROVE'])
        self.assertEqual([m for m,_ in asked],['deepseek-flash','deepseek-flash','deepseek-v4-pro']);self.assertEqual(edits,[])
        self.assertEqual(log,[(1,'DeepSeek Flash'),(2,'DeepSeek Flash'),(3,'DeepSeek Pro')]);self.assertEqual(self.job()['status'],'awaiting')
        self.assertIn('The tests failed.',asked[1][1]);self.assertNotIn('secret log line',str(asked))

    def without_codex(self, replies, *claude, on='on'):
        """Codex refuses to run. DeepSeek is simulated, the Claude CLI is the fake one in the real sandbox."""
        self.cli('intelligence','p','--source','app.py','--implement');self.cli('set','backup_review',on)
        self.script(list(claude) or [{}],[dict(crash=True,says='Usage limit.')])
        with patch.object(intelligence,'generate',side_effect=[('ok',r,100) for r in replies]):self.tick()
        return self.job()['status'],[r['provider'] for r in self.db.execute('select provider from calls order by id')]

    def test_claude_stands_in_for_codex_on_deepseeks_work(self):
        self.assertEqual(self.without_codex([self.replacement(0,1)],dict(verdict='APPROVE')),('awaiting',['codex','claude']))
        seen=self.log(t.store.CLAUDE_CFG)[0]['prompt'];self.assertIn('+x = 1',seen);self.assertIn('security holes',seen)
        self.assertEqual(self.job()['review'],'Claude looked.')

    def test_the_stand_in_is_off_by_default_and_never_reviews_claudes_own_work(self):
        self.assertEqual(self.without_codex([self.replacement(0,1)],dict(verdict='APPROVE'),on='off'),('unreviewed',['codex']))
        self.setUp();self.assertEqual(self.without_codex(['{"escalate":true}']*3,dict(files={'app.py':'x = 9\n'}),dict(verdict='APPROVE')),('unreviewed',['claude','codex']))

    def test_the_stand_in_can_ask_for_corrections_within_the_call_limit(self):
        three=[self.replacement(i,i+1) for i in range(3)]
        for limit,replies,claude,calls in ((0,three,[],['codex','claude']*3),(5,three[:2],[],['codex','claude']*2),
                (6,[*three[:2],'{"escalate":true}'],[dict(verdict='REVISE')]*2+[dict(files={'app.py':'x = 9\n'})],['codex','claude']*2+['claude','codex'])):
            self.setUp();self.cli('set','max_calls_day',limit)
            status,made=self.without_codex(replies,*(claude or [dict(verdict='REVISE')]))
            self.assertEqual(made,calls);self.assertIn(status,('held','unreviewed'));self.assertLessEqual(len(made),pipeline.most_calls(self.db,'p'))

    def test_pausing_during_the_review_keeps_the_tested_change(self):
        def refuse(*_):t.store.put(self.db,'paused',True);raise models.Unavailable('Codex failed: Usage limit.')
        with patch.object(models,'review',side_effect=refuse),patch.object(models,'backup_review') as backup:
            self.assertEqual(self.without_codex([self.replacement(0,1)])[0],'unreviewed')
        backup.assert_not_called()

    def test_a_broken_gateway_key_does_not_lose_the_tested_change(self):
        for broken in (PermissionError('key'),AttributeError('usage')):
            self.setUp()
            with patch.object(models,'backup_review',side_effect=broken):self.assertEqual(self.without_codex([self.replacement(0,1)])[0],'unreviewed')

    def test_turning_the_stand_in_on_does_not_change_a_running_job(self):
        def refuse(*_):self.cli('set','backup_review','on');raise models.Unavailable('Codex failed: Usage limit.')
        with patch.object(models,'review',side_effect=refuse),patch.object(models,'backup_review') as backup:self.without_codex([self.replacement(0,1)],on='off')
        backup.assert_not_called()

    def test_a_stand_in_that_fails_or_writes_leaves_the_change_saved(self):
        for step in (dict(crash=True),dict(verdict='APPROVE',files={'app.py':'x = 5\n'})):
            self.setUp();self.assertEqual(self.without_codex([self.replacement(0,1)],step),('unreviewed',['codex','claude']))
            self.assertIn('Usage limit.',self.job()['note'])

    def test_the_stand_in_also_reviews_saved_changes_later(self):
        self.without_codex([self.replacement(0,1)],on='off');self.cli('set','backup_review','on')
        self.script([dict(verdict='APPROVE')],[dict(crash=True)]);self.db.execute('update jobs set updated=updated-7200');self.tick()
        self.assertEqual(self.job()['status'],'awaiting')

    def test_attempts_are_limited(self):
        asked,edits,_=self.run_with([self.replacement(i,i+1) for i in range(5)],[(False,'x')]*5,[])
        self.assertEqual((len(asked),edits,self.job()['status']),(3,[],'held'))

    def test_editor_gets_the_reviewers_reasons_once(self):
        asked,edits,_=self.run_with([self.replacement(0,1),self.replacement(1,2),'{"escalate":true}'],[(True,'')]*3,['REVISE','REVISE','APPROVE'],['x = 9\n'])
        self.assertIn('Handle negatives',asked[1][1]);self.assertIn('Handle negatives',edits[0]);self.assertEqual(self.job()['status'],'awaiting')

    def test_a_small_daily_limit_means_two_attempts_not_a_standstill(self):
        self.cli('set','max_calls_day',4)
        asked,_,_=self.run_with([self.replacement(0,1),self.replacement(1,2)],[(False,'x')]*2,[])
        self.assertEqual((len(asked),self.job()['status']),(2,'held'))
        self.assertEqual([pipeline.most_calls(self.db,n) for n in ('p','unrelated')],[4,4])
        self.cli('set','max_calls_day',0);self.assertEqual([pipeline.most_calls(self.db,n) for n in ('p','unrelated')],[5,4])

    def test_a_project_that_needs_more_calls_does_not_block_the_others(self):
        self.cli('intelligence','p','--source','app.py','--implement');self.cli('loop','p','--off')
        self.project(self.repo(),name='q');self.cli('set','max_calls_day',5);self.cli('set','jobs_per_tick',5)
        self.db.execute("insert into calls(job,provider,model,started) values(0,'claude','m',?)",(t.time.time(),))
        def started():
            with patch.object(pipeline.multiprocessing,'get_context') as ctx:pipeline._start(self.db,lambda *_:None,[])
            return [c.kwargs['args'][2]['name'] for c in ctx.return_value.Process.call_args_list]
        self.assertEqual(started(),['q'])
        self.db.execute("update tasks set status='done'");self.cli('loop','q');self.assertEqual(started(),['q'])      # nobody queued work, so q finds its own in a later round

    def test_flash_and_pro_stay_different_models(self):
        with patch.dict(t.os.environ,DEEPSEEK_MODEL='deepseek-v4-pro'):
            asked,_,_=self.run_with([self.replacement(0,1),self.replacement(1,2),self.replacement(2,3)],[(False,'x')]*2+[(True,'')],['APPROVE'])
        self.assertEqual([m for m,_ in asked],['deepseek-flash']*2+['deepseek-v4-pro'])

    def test_claude_never_gets_more_than_two_attempts_in_a_job(self):
        asked,edits,_=self.run_with(['bad','bad'],[(False,'x')]*5,[],['x = 1\n','x = 2\n','x = 3\n'])
        self.assertEqual((len(asked),len(edits),self.job()['status']),(2,2,'held'))

    def test_an_earlier_failure_starts_higher_and_says_why(self):
        self.run_with([self.replacement(0,1)],[(True,'')],['HOLD'])
        self.db.execute("update jobs set note='Broke the parser'");self.db.execute("update tasks set status='queued'")
        self.cli('set','share_flash',0);self.cli('set','share_pro',100)
        asked,_,log=self.run_with([self.replacement(0,2)],[(True,'')],['APPROVE'])
        self.assertEqual((asked[0][0],log),('deepseek-v4-pro',[(1,'DeepSeek Pro')]));self.assertIn('Broke the parser',asked[0][1])

    def test_a_clash_with_another_agent_goes_to_claude(self):
        self.cli('set','agents_per_project',2)
        self.run_with([self.replacement(0,1)],[(True,'')],['APPROVE'])
        self.assertEqual(self.job()['status'],'awaiting');self.cli('task','p','Fix y');self.db.execute('delete from edit_log')
        asked,edits,log=self.run_with([self.replacement(0,5),self.replacement(0,7)],[(True,'')],['APPROVE'],['x = 0\ny = 1\n'])
        self.assertEqual((len(asked),len(edits),log),(1,1,[(1,'Claude')]))      # DeepSeek Pro never gets to try
        self.assertIn("clashes with another agent's change",self.cli('show',self.job()['id']))

    def test_a_correction_that_undoes_the_edit_moves_up(self):
        asked,edits,log=self.run_with([self.replacement(0,1),self.replacement(1,0),self.replacement(0,2)],[(False,'x'),(True,'')],['APPROVE'])
        self.assertEqual((edits,log[-1],self.job()['status']),([],(3,'DeepSeek Pro'),'awaiting'))

    def test_a_late_revision_goes_back_to_its_editor_once(self):
        def late(*end):
            self.db.execute('update jobs set updated=updated-7200')
            with patch.object(models,'review',return_value=dict(verdict='REVISE',reasons='Handle negatives. '+'y'*400+' End.')):self.tick()
            self.assertEqual((self.job()['status'],self.task()['status']),end or ('rejected','queued'))
        away=lambda *a:(_ for _ in ()).throw(models.Unavailable('limit'))
        def run(replies):
            self.cli('intelligence','p','--source','app.py','--implement');asked=[]
            def generate(kind,model,key,prompt):asked.append((model,prompt));return 'ok',replies.pop(0),100
            with patch.object(intelligence,'generate',generate),patch.object(pipeline,'test',return_value=(True,'')),patch.object(models,'review',side_effect=away),patch.object(models,'edit') as claude:self.tick()
            claude.assert_not_called();self.assertEqual(self.job()['status'],'unreviewed');return asked
        self.assertEqual([m for m,_ in run([self.replacement(0,1)])],['deepseek-flash']);late()
        asked=run([self.replacement(1,2)]);self.assertEqual([m for m,_ in asked],['deepseek-flash'])
        self.assertIn('End.',asked[0][1]);self.assertIn('turned down',asked[0][1]);late()
        self.assertEqual([m for m,_ in run([self.replacement(2,3)])],['deepseek-v4-pro'])      # one correction was enough
        late('held','held')      # three edits are the limit, also across late reviews

    def test_a_late_revision_after_two_edits_leaves_one(self):
        self.run_with([self.replacement(0,1),self.replacement(1,2)],[(False,'x'),(True,'')],['APPROVE'])
        self.db.execute("update jobs set status='rejected',note='Handle negatives'");self.db.execute("update tasks set status='queued',next_at=0");self.db.execute('update carry set ready=2')
        asked,edits,_=self.run_with([self.replacement(2,3)]+['bad']*3,[(True,'')]*3,['REVISE'],['x = 7\n']*2)
        self.assertEqual(([m for m,_ in asked],edits,self.job()['status']),(['deepseek-v4-pro'],[],'held'))

    def test_a_persons_request_goes_to_claude_even_without_the_patch(self):
        for patch_left in (True,False):
            self.setUp();self.run_with([self.replacement(0,1)],[(True,'')],['APPROVE'])
            self.db.execute("update jobs set status='rejected',note=?",(pipeline.REDO['rejected']+'Private wish',));self.db.execute("update tasks set status='queued',next_at=0")
            self.db.execute('update carry set ready=2' if patch_left else 'delete from carry')
            asked,edits,log=self.run_with([],[(True,'')],['APPROVE'],['x = 3\n'])
            self.assertEqual((asked,len(edits),log),([],1,[(1,'Claude')]));self.assertIn('Private wish',edits[0])

    def test_other_peoples_pr_titles_never_reach_deepseek(self):
        self.cli('intelligence','p','--source','app.py','--implement');asked=[]
        def generate(kind,model,key,prompt):asked.append(prompt);return 'ok','{"escalate":true}',100
        p=self.db.execute('select * from projects').fetchone();studio.seed(self.db,p);base=pipeline.text(self.repo_path,'rev-parse','HEAD')
        with patch.object(intelligence,'generate',generate),patch.object(pipeline,'test',return_value=(True,'')),patch.object(models,'edit',return_value=dict(status='skip',title='',summary='No')) as claude:
            pipeline.run_task(self.db,p,self.task(),base,None,['Secret merger plan'],'',lambda s:None)
        self.assertTrue(asked);self.assertNotIn('Secret merger',str(asked));self.assertIn('Secret merger',claude.call_args.args[-1])

    def test_a_clash_saved_while_deepseek_was_writing_goes_to_claude(self):
        real=intelligence.implement
        def slow(db,name,repo,advice):
            got=real(db,name,repo,advice);p=db.execute('select * from projects').fetchone()
            db.execute("insert into tasks(id,project,source,ref,title,body,created) values(900,'p','you','z','Other','',0)")
            db.execute("insert into jobs(task,project,key,github,base,branch,status,created,updated) values(900,'p',?,'','b','x','awaiting',0,0)",(p['key'],))
            db.execute("insert into carry values(900,?,0)",(b'diff --git a/app.py b/app.py\n--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-x = 0\n+x = 9\n',));return got
        with patch.object(intelligence,'implement',slow):
            self.cli('intelligence','p','--source','app.py','--implement')
            with patch.object(intelligence,'generate',return_value=('ok',self.replacement(0,5),1)),patch.object(pipeline,'test',return_value=(True,'')),patch.object(models,'edit',return_value=dict(status='skip',title='',summary='No')) as claude:self.tick()
        self.assertEqual(claude.call_count,1,self.job()["note"])

    def test_a_retry_corrects_what_the_failed_job_left(self):
        for last,verdicts,told in ((False,[],'The tests failed.'),(True,['REVISE'],'Handle negatives')):
            with self.subTest(told):
                self.setUp()
                self.run_with([self.replacement(0,1),self.replacement(1,2),self.replacement(2,3)],[(False,'secret log line')]*2+[(last,'secret log line')],verdicts)
                self.assertEqual(self.job()['status'],'held');pipeline.tidy(self.db)
                self.cli('retry',str(self.task()['id']))
                asked,edits,_=self.run_with([self.replacement(3,4)],[(True,'')],['APPROVE'],['x = 4\n'])
                sent=str(asked)+str(edits);self.assertIn(told,sent);self.assertNotIn('secret log line',str(asked))
                self.assertEqual((self.job()['status'],self.db.execute('select count(*) from jobs').fetchone()[0]),('awaiting',2))
                self.assertIn(b'+x = 4',(store.JOBS/str(self.job()['id'])/'change.patch').read_bytes())
                self.tearDown()

    def test_work_held_for_a_person_is_not_kept(self):
        self.run_with([self.replacement(0,1)],[(True,'')],['HOLD']);pipeline.tidy(self.db)
        self.assertEqual((self.job()['status'],self.db.execute('select count(*) from carry').fetchone()[0]),('held',0))

    def test_a_clashing_late_correction_keeps_the_reviewed_change(self):
        self.run_with([self.replacement(0,1)],[(True,'')],['APPROVE']);first=self.job()
        self.db.execute("update jobs set status='rejected',note='Handle negatives'");self.db.execute("update tasks set status='queued',next_at=0");self.db.execute('update carry set ready=2')
        self.cli('intelligence','p','--source','app.py','--implement');seen=[]
        def edit(db,job,repo,prompt):seen.append((repo/'app.py').read_text());return dict(status='skip',title='',summary='No')
        with patch.object(intelligence,'generate',return_value=('ok',self.replacement(1,2),1)),patch.object(pipeline,'test',return_value=(True,'')),patch.object(models,'edit',edit), \
             patch.object(pipeline,'fitting',side_effect=[{7},set()]):self.tick()
        self.assertEqual(seen,['x = 1\n'])

    def test_routing(self):
        def level(title,body='',source='you',failures=0):return route.difficulty(dict(title=title,body=body,source=source),failures)
        self.assertEqual([level('Fix typo'),level('Add it','x'*1600),level('Redesign storage'),level('Fix typo',failures=1),level('Fix typo',failures=9)],[0,1,2,1,2])
        self.assertEqual([level(l+' / cycle 3',source='studio') for l,_ in studio.LENSES],[0,0,2,0,0,1,0,2,1,2,2])
        self.db.execute('delete from edit_log')
        picked=[route.choose(self.db,i,0) for i in range(100)]
        self.assertEqual([picked.count(e) for e in route.LADDER],[50,10,40])
        self.assertEqual({route.choose(self.db,i,2) for i in range(100,120)},{'Claude'})      # quality first: complex work never goes down
        self.cli('set','share_flash',0);self.cli('set','share_pro',0);self.assertEqual(route.choose(self.db,200,0),'Claude')
        for bad in ('-1','101'):
            with self.assertRaises(SystemExit):self.cli('set','share_flash',bad)
        self.assertIn('target 100%',self.cli('status'))

    def test_listed_folder_and_large_file(self):
        big='\n'.join('filler_%d = 1'%i for i in range(9000))+'\ndef parse_colour(): pass\n'
        self.commit(self.repo_path,{'src/big.py':big.encode(),'src/other.py':b'a = 1\n','private/no.py':b'n = 1\n','src/.env.py':b'z = 1\n','tests/test_big.py':b'import big\n'})
        got=intelligence.excerpts(self.repo_path,['src/','tests/'],'Fix parse_colour')
        self.assertEqual(list(got),['src/big.py','tests/test_big.py','src/other.py'])
        start,part=got['src/big.py'];self.assertIn('parse_colour',part);self.assertLessEqual(len(part),intelligence.ROOM_PER_FILE)
        self.assertEqual(big.splitlines()[start-1],part.splitlines()[0])
        self.commit(self.repo_path,{'was_file.py/private.py':b'n = 1\n'})
        self.assertEqual(intelligence.excerpts(self.repo_path,['was_file.py','src/other.py'],'x').keys(),{'src/other.py'})
        with self.assertRaises(SystemExit):self.cli('intelligence','p','--source','../')
        with self.assertRaises(SystemExit):self.cli('intelligence','p','--source','.git/')

    def test_several_edits_in_one_file(self):
        (self.repo_path/'app.py').write_text('a = 1\nb = 2\n')
        def run(*edits):return intelligence.implement(self.db,'p',self.repo_path,dict(draft=json.dumps(dict(title='T',summary='S',edits=[dict(path='app.py',old=o,new=n) for o,n in edits])),_scope=(self.config['generation'],{'app.py':[1,'a = 1\nb = 2\n']},[])))[0]
        self.assertIsNone(run(('a = 1','a = 3'),('missing','x')));self.assertEqual((self.repo_path/'app.py').read_text(),'a = 1\nb = 2\n')
        self.assertIsNone(run(('a = 1\nb','c'),('b = 2','d')))
        (self.repo_path/'app.py').write_text('a = 1\nb = 2\nunseen\na = 1\n')      # the second a = 1 was not shown
        self.assertIsNone(run(('a = 1\nb = 2','c = 3'),('a = 1','stolen')));self.assertIn('unseen\na = 1',(self.repo_path/'app.py').read_text())
        (self.repo_path/'app.py').write_text('a = 1\nb = 2\n')
        (self.repo_path/'app.py').write_text('a\na\na\n')      # line 1 was not shown, and the match overlaps itself
        one=json.dumps(dict(title='T',summary='S',edits=[dict(path='app.py',old='a\na\n',new='b\n')]))
        self.assertIsNone(intelligence.implement(self.db,'p',self.repo_path,dict(draft=one,_scope=(self.config['generation'],{'app.py':[2,'a\na\n']},[])))[0])
        (self.repo_path/'app.py').write_text('a = 1\nb = 2\n')
        self.assertTrue(run(('a = 1','a = 3'),('b = 2','b = 4')));self.assertEqual((self.repo_path/'app.py').read_text(),'a = 3\nb = 4\n')

    def test_new_files_only_inside_listed_folders(self):
        self.commit(self.repo_path,{'src/a.py':b'a = 1\n','src/hidden.py':b'h = 1\n','private/no.py':b'n = 1\n'})
        (self.repo_path/'src/out').symlink_to(self.repo_path/'private')
        def run(*edits):return intelligence.implement(self.db,'p',self.repo_path,dict(draft=json.dumps(dict(title='T',summary='S',edits=[dict(path=p,old=o,new=n) for p,o,n in edits])),_scope=(self.config['generation'],{'src/a.py':[1,'a = 1\n']},['src/'])))
        for bad in ('private/new.py','src/../private/new.py','src/out/new.py','src/hidden.py','src/none/new.py','src/.new.py','src/new.sh','new.py','/tmp/new.py','src/'):
            self.assertIsNone(run(('src/a.py','a = 1','a = 2'),(bad,'','n = 2\n'))[0],bad)
        self.assertIsNone(run(('src/new.py','','n = 1\n'),('src/new.py','','n = 2\n'))[0]);self.assertIsNone(run(('src/new.py','',' '))[0])
        self.assertIsNone(run(('src/new.py','','password = "abcdefghijklmnop"\n'))[0])
        self.assertEqual(((self.repo_path/'src/a.py').read_text(),(self.repo_path/'src/new.py').exists(),(self.repo_path/'private/new.py').exists()),('a = 1\n',False,False))
        self.assertTrue(run(('src/a.py','a = 1','a = 2'),('src/new.py','','n = 1\n'))[0])
        self.assertEqual(((self.repo_path/'src/a.py').read_text(),(self.repo_path/'src/new.py').read_text()),('a = 2\n','n = 1\n'))

    def test_a_slow_answer_survives_another_request(self):
        cfg=dict(self.db.execute('select * from intelligence').fetchone() or {}) or dict(project='p',generation=self.config['generation'],quota=99)
        calls=[]
        def generate(kind,model,key,prompt):
            calls.append(prompt)
            if prompt=='slow':
                with patch.object(intelligence.time,'time',return_value=t.time.time()+1200):self.assertEqual(intelligence.ask(self.db,cfg,2,'implement','quick',60),'quick')
            return 'ok',prompt,5
        with patch.dict(t.os.environ,dict(DEEPSEEK_API_KEY='dummy')),patch.object(intelligence,'generate',side_effect=generate):
            self.assertEqual(intelligence.ask(self.db,cfg,1,'implement','slow',86400),'slow')
        self.assertEqual(calls,['slow','quick'])

    def test_a_correction_sees_its_own_files_and_errors(self):
        self.commit(self.repo_path,{'src/a.py':b'colour = 1\n','src/b.py':b'colour = 2\n','private/no.py':b'n = 1\n'})
        self.commit(self.repo_path,{'src/new.py':b'n = 1\n'})
        self.cli('intelligence','p','--source','src/','--implement')
        project=self.db.execute('select * from projects').fetchone(); prompts=[]
        said='The tests failed:\nsrc/new.py:3: error: no such thing\nprivate/no.py:1: error: hidden\nsrc/a.py quoted\n  private line'
        with patch.object(intelligence,'ROOM',2030),patch.object(intelligence,'ask',side_effect=lambda *a,**k:prompts.append(a[4]) or ''):
            for correction in (False,True):intelligence.prepare(self.db,project,dict(source='you',title='Fix colour',body=''),self.repo_path,1,direct=True,correction=correction,feedback=said if correction else '')
        self.assertNotIn('src/new.py',prompts[0].split('"files"')[1].split('"src/a.py"')[0])
        sent=json.loads(prompts[1][prompts[1].index('{"task"'):])
        self.assertEqual(next(iter(sent['files'])),'src/new.py')
        self.assertEqual(sent['turned_down'],'The tests failed.\nsrc/new.py:3: error: no such thing')

    def test_deepseek_cannot_override_hold(self):
        self.direct_job([self.replacement(0,42)],verdict='HOLD')
        self.assertEqual(self.job()['status'],'held')

    def test_no_partial_or_escaped_edits(self):
        data=json.loads(self.replacement(0,1))
        data['edits'].append(dict(path='../outside.py',old='a',new='b'))
        advice=dict(draft=json.dumps(data),_scope=(self.config['generation'],{'app.py':[1,'x = 0'],'other.py':[1,'a']},[]))
        self.assertIsNone(intelligence.implement(self.db,'p',self.repo_path,advice)[0])
        self.assertEqual((self.repo_path/'app.py').read_text(),'x = 0\n')

    def test_public_check_only(self):
        self.cli('intelligence','p','--topic','safe topic','--check-research','--source','app.py')
        with patch.object(intelligence,'post',self.respond):
            intelligence.prepare(self.db,dict(name='p'),dict(source='studio',title='private title',body='b'),self.repo_path,1)
        google = [str(d) for h,d in self.calls if h.startswith('generativelanguage')]
        self.assertEqual(len(google),1)
        self.assertIn('example.org/study',google[0])
        self.assertNotIn('private title',google[0])
        self.assertNotIn('app.py',google[0])

    def test_invalid_edits_escalate(self):
        self.cli('intelligence','p','--source','app.py','--implement')
        with patch.object(intelligence,'generate',return_value=('ok','malformed',10)), \
             patch.object(pipeline,'test',return_value=(True,'')), \
             patch.object(models,'edit',return_value=dict(status='skip',title='none',summary='none')) as claude:
            self.tick()
        self.assertEqual(claude.call_count,1,self.job()["note"])
        self.assertIn('Claude DeepSeek Pro: malformed implementation',self.cli('show',self.job()['id']))

    def respond(self, host, path, headers, data):
        self.calls.append((host,data))
        if host.startswith('generativelanguage'):
            return 200,dict(candidates=[dict(finishReason='STOP',content=dict(parts=[dict(text='secret musing',thought=True),dict(text='Misses negatives')]))],usageMetadata=dict(totalTokenCount=77))
        if path.startswith('/anthropic'):
            return 200,dict(stop_reason='end_turn',content=[dict(type='text',text='Measure friction',citations=[dict(url='https://example.org/study#1')])],usage=dict(input_tokens=5,output_tokens=6))
        return 200,dict(choices=[dict(finish_reason='stop',message=dict(content='x = 42'))],usage=dict(total_tokens=123))

    def test_topic_chosen_for_google_waits_for_a_yes(self):
        project=self.db.execute('select * from projects').fetchone()
        def hosts(**keys):
            self.calls.clear();self.db.execute('delete from advice')
            env={k:v for k,v in t.os.environ.items() if k not in ('GEMINI_API_KEY','DEEPSEEK_API_KEY')}
            with patch.dict(t.os.environ,dict(env,**keys),clear=True),patch.object(intelligence,'post',side_effect=self.respond):
                intelligence.prepare(self.db,project,dict(source='studio',title='t',body='b'),self.repo_path,1)
            return [h for h,_ in self.calls]
        both=dict(GEMINI_API_KEY='dummy-google',DEEPSEEK_API_KEY='dummy-deep')
        self.cli('intelligence','p','--topic','public question')
        self.db.executescript('drop table deepseek_topic; drop table gemini_check');store.connect().close()      # a database from before the change
        self.assertEqual((hosts(GEMINI_API_KEY='dummy-google'),hosts(**both)),([],[]));self.assertIn('paused',self.cli('intelligence','p'))
        self.cli('intelligence','p','--topic','public question');self.assertEqual(hosts(**both),['api.deepseek.com'])

    def test_pipeline(self):
        def refine(db,j,repo,prompt):
            self.assertIn('example.org/study', prompt)
            self.assertIn('x = 42',prompt)
            self.assertIn('Misses negatives',prompt)
            self.assertNotIn('secret musing',prompt)
            self.assertEqual((repo/'app.py').read_text(), 'x = 0\n')
            (repo/'app.py').write_text('x = 43\n')
            return dict(status='changed',title='Improve',summary='New')
        with patch.object(intelligence,'post',self.respond), patch.object(pipeline,'sandbox',return_value=(0,b'',b'')), patch.object(models,'edit',refine), patch.object(models,'review',return_value=dict(verdict='APPROVE',reasons='OK')) as review:
            self.tick()
        self.assertEqual(self.job()['status'],'awaiting',self.job()['note'])
        self.assertIn('+x = 43', review.call_args.args[-1])
        self.assertNotIn('example.org/study', review.call_args.args[-1])
        self.assertEqual(['deepseek' in host for host,_ in self.calls],[True,True,False])
        self.assertNotIn('Private project', str(self.calls[0]))
        self.assertNotIn('x = 0', str(self.calls[0]))
        self.assertIn('x = 0', str(self.calls[1]))
        self.assertIn('x = 42', str(self.calls[2]))
        self.assertIn('123',self.cli('usage'))

    def test_gemini_sees_nothing_without_check(self):
        self.cli('intelligence','p','--source','app.py')
        with patch.object(intelligence,'post',self.respond):
            d = intelligence.prepare(self.db,dict(name='p'),dict(source='you',title='Fix',body=''),self.repo_path,1)
        self.assertEqual(list(d),['draft'])
        self.assertEqual([host for host,_ in self.calls],['api.deepseek.com'])

    def test_cache_quota_and_opt_out(self):
        self.cli('intelligence','p','--source','app.py','--requests',1)
        cfg = self.db.execute('select * from intelligence').fetchone()
        with patch.object(intelligence,'post',self.respond):
            for _ in range(2): self.assertTrue(intelligence.ask(self.db,cfg,1,'draft','hello',60))
            self.assertFalse(intelligence.ask(self.db,cfg,2,'draft','new',60))
            self.cli('intelligence','p','--off')
            self.assertFalse(intelligence.ask(self.db,cfg,3,'draft','hello',60))
        self.assertEqual(len(self.calls),1)

    def test_memory_is_project_scoped(self):
        self.project(self.repo(),name='q',task='Other')
        for name in ['p','q']:
            self.cli('task',name,'Fix')
            for i in range(8):
                self.db.execute("""insert into jobs(task,project,key,github,base,branch,status,created,updated,title)
                    values(?,?,?,'','a','b','rejected',1,1,?)""",(self.task()['id'],name,name,name+'-idea'+str(i)))
        with patch.object(intelligence,'post',self.respond):
            for _ in range(2):
                d = intelligence.prepare(self.db,dict(name='p'),dict(source='you',title='Fix',body=''),self.repo_path,90)
                self.assertEqual(d['memory'],'x = 42')
        self.assertIn('p-idea0',str(self.calls[0]))
        self.assertNotIn('q-idea',str(self.calls))
        self.assertEqual(len(self.calls),3)      # memory, draft and check, then the cache

    def test_private_files(self):
        self.assertFalse(intelligence.allowed('../a.py'))
        self.assertFalse(intelligence.allowed('.git/a.py'))
        self.assertFalse(intelligence.allowed('.env'))
        self.assertTrue(intelligence.allowed('bot.mjs'))
        self.commit(self.repo_path,{'secret.py':b'password="a-long-private-string"','link.py':b'harmless'})
        (self.repo_path/'link.py').unlink()
        (self.repo_path/'link.py').symlink_to('app.py')
        self.assertEqual(intelligence.excerpts(self.repo_path,['secret.py','link.py'],'fix'),{})
        with patch.object(intelligence,'post') as post:
            self.assertFalse(intelligence.ask(self.db,self.config,1,'draft','dummy-google',30))
            post.assert_not_called()

    def test_quota_errors_and_missing_citations(self):
        with patch.object(intelligence,'post',return_value=(429,{})) as post:
            for topic in ['one','two']:
                self.assertFalse(intelligence.ask(self.db,self.config,1,'research',topic,30))
            self.assertEqual(post.call_count,1)
        with patch.object(intelligence,'post',return_value=(200,dict(stop_reason='end_turn',content=[dict(type='text',text='No sources')],usage={}))):
            self.assertEqual(intelligence.generate('research','g','key','topic')[0],'uncited')

    def test_failure_keeps_editor(self):
        with patch.object(intelligence,'post',side_effect=TimeoutError('dummy-deep')), patch.object(pipeline,'sandbox',return_value=(0,b'',b'')), patch.object(models,'edit',return_value=dict(status='skip',title='Skip',summary='No change')) as edit:
            self.tick()
        self.assertEqual(self.job()['status'],'skipped')
        self.assertNotIn('dummy-deep',self.cli('intelligence','p'))
        self.assertEqual(edit.call_count,1)

if __name__=='__main__':
    try:unittest.main(verbosity=2)
    finally:shutil.rmtree(t.TMP,ignore_errors=True)
