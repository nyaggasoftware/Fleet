"""A temporary simulated portfolio. No credentials, network or model calls."""
import os, tempfile, sys, time
with tempfile.TemporaryDirectory(prefix='fleet-demo-') as tmp:
    os.environ['FLEET_HOME']=tmp
    import store,studio
    from types import SimpleNamespace
    db=store.connect()
    now=time.time()
    store.put(db,'tick_finished',now)
    for i in range(20):
        name=(['photo-app','recipe-site','chat-bot','budget-tool','weather-cli','quiz-game']+[f'demo-{k:02}' for k in range(7,21)])[i]
        db.execute('insert into projects values(?,?,?,?,?,?,?)',(name,'/demo',None,name,'true','[]',now+i))
        db.execute('insert into studio values(?,?,?,?,?,?)',(name,'Demo only',6,0,i,1))
        studio.seed(db,db.execute('select * from projects where name=?',(name,)).fetchone())
        if i>=12:continue
        state=['running','awaiting','held','skipped','exported','merged'][i%6]
        title=['Preview the first highlight','Explain build tradeoffs','Label frequency peaks'][i] if i<3 else studio.LENSES[i%10][0]
        db.execute("insert into jobs(task,project,key,github,base,branch,status,created,updated,title,summary) values(?,?,?,?,?,?,?,?,?,?,?)",
                   (i+1,name,name,'','demo','sample',state,now,now,title,'SIMULATION • '+title))
        db.execute("update tasks set status=? where id=?",('running' if state=='running' else 'done',i+1))
        studio.phase(db,i+1,'Claude' if i==0 else 'Codex')
    studio.board(db,SimpleNamespace(label='DEMO',once='--once' in sys.argv))
    db.close()
