"""Which model writes a change. Difficulty decides who may, soft targets decide who does. Codex reviews every one of them, or Claude for DeepSeek's when backup_review is on."""
import re

LADDER = ('DeepSeek Flash', 'DeepSeek Pro', 'Claude')      # a failure moves one step to the right
LEVELS = ('routine', 'moderate', 'complex')
WINDOW = 100
HARD = re.compile(r'(?i)\b(architect\w*|redesign\w*|re-?writ(?:e|es|ing)|refactor\w*|migrat\w*|concurren\w*|race condition\w*|deadlock\w*|security|authenticat\w*|encrypt\w*|protocol\w*)\b')
LENS = {'Design': 2, 'Invention': 2, 'Wildcard': 2, 'Alternatives': 2, 'Power user': 1, 'Performance': 1}      # open-ended ideas need judgement, the rest are small fixes

def difficulty(task, failures=0):
    """0 routine, 1 moderate, 2 complex. shortcut: reads words and length, not the code. Use outcomes per editor once there are enough."""
    if task['source'] == 'studio': level = LENS.get(task['title'].split(' / cycle ')[0], 0)
    else:
        said = task['title'] + '\n' + task['body']
        level = 2 if HARD.search(said) or len(said) > 5000 else 1 if len(said) > 1500 else 0
    return min(2, level + failures)

def shares(db):
    """Who wrote the first attempt of the latest jobs, in percent."""
    rows = [r[0] for r in db.execute("select editor from edit_log where attempt=1 and editor<>'carried patch' order by job desc limit ?", (WINDOW,))]
    return {e: 100 * sum(r.startswith(e) or e == LADDER[0] and r == 'DeepSeek' for r in rows) / max(1, len(rows)) for e in LADDER}, len(rows)

def targets(db):
    import store
    flash, pro = store.get(db, 'share_flash'), store.get(db, 'share_pro')
    return dict(zip(LADDER, (flash, pro, 100 - flash - pro)))

def choose(db, jid, level):
    """The allowed editor furthest below its target. Written down at once, so jobs starting together spread out."""
    db.execute('begin immediate')
    try:
        want, (have, _) = targets(db), shares(db)
        editor = max((e for e in LADDER[level:] if want[e] > 0 or e == 'Claude'), key=lambda e: want[e] - have[e])
        note(db, jid, 1, editor, 'planned')
        db.execute('commit')
        return editor
    except BaseException:
        db.execute('rollback'); raise

def note(db, jid, attempt, editor, reason):
    db.execute('insert or replace into edit_log values(?,?,?,?)', (jid, attempt, editor, reason))

def above(editor): return LADDER[min(2, LADDER.index(editor) + 1)]
