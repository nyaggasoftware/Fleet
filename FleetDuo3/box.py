"""Process running and the bubblewrap sandbox. Nothing AI-written runs outside sandbox()."""
import os, resource, shutil, signal, subprocess, tempfile, time
from pathlib import Path

OUT_CAP = 20_000_000         # bytes of captured output
FILE_CAP = 2 * 2**30         # largest single file a child may write
FLOOR = 2**30                # kill the child if free disk drops below this

class Failed(RuntimeError):
    pass

class Limit(Failed):
    """The child itself ran too long or printed too much, as opposed to a fault on this machine."""

def run(argv, cwd, env, timeout, stdin=b'', disk=None):
    """Run to completion. Always kills the whole process group, also on SIGTERM or Ctrl-C."""
    def limits():
        resource.setrlimit(resource.RLIMIT_FSIZE, (FILE_CAP, FILE_CAP))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    with tempfile.TemporaryFile() as i, tempfile.TemporaryFile() as o, tempfile.TemporaryFile() as e:
        i.write(stdin); i.seek(0)
        p = subprocess.Popen(argv, cwd=cwd, env=env, stdin=i, stdout=o, stderr=e,
                             start_new_session=True, preexec_fn=limits)
        end = time.monotonic() + timeout
        try:
            while p.poll() is None:
                if time.monotonic() > end:
                    raise Limit(f'{Path(argv[0]).name} timed out after {timeout:.0f}s')
                if os.fstat(o.fileno()).st_size + os.fstat(e.fileno()).st_size > OUT_CAP:
                    raise Limit('output limit exceeded')
                if shutil.disk_usage(disk or cwd).free < FLOOR:
                    raise Failed('disk almost full')
                time.sleep(.05)
        finally:
            try: os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError: pass
            p.wait()
        o.seek(0); e.seek(0)
        return p.returncode, o.read(OUT_CAP), e.read(OUT_CAP)

def tool(name):
    """Command prefix for a CLI, plus the read-only mounts it needs when installed outside /usr."""
    found = shutil.which(name)
    if not found:
        raise Failed(f'{name} is not on PATH')
    real = Path(found).resolve()
    argv, mounts, parts = [str(real)], [], real.parts
    if not real.is_relative_to('/usr'):
        top = Path(*parts[:parts.index('node_modules') + 1]) if 'node_modules' in parts else real
        mounts = [(top, top)]
    with open(real, 'rb') as f: first = f.readline(200)
    if first.startswith(b'#!/usr/bin/env node'):      # node itself may live outside /usr too
        node, more = tool('node')
        argv, mounts = node + argv, mounts + more
    return argv, mounts

def sandbox(argv, work, *, writable, net=False, ro=(), rw=(), env=None, timeout=600, stdin=b''):
    """work becomes /work. No home, no host environment, no host processes, no state directory.
    net=False gives an empty network namespace, so there is not even host localhost."""
    a = [shutil.which('bwrap') or '/usr/bin/bwrap', '--unshare-all', '--die-with-parent', '--new-session', '--clearenv']
    if net: a.append('--share-net')
    a += ['--ro-bind', '/usr', '/usr']
    for d in ('/bin', '/sbin', '/lib', '/lib64'):
        p = Path(d)
        if p.is_symlink(): a += ['--symlink', os.readlink(d), d]
        elif p.exists(): a += ['--ro-bind', d, d]
    for f in ('passwd', 'group', 'nsswitch.conf', 'hosts', 'localtime', 'ld.so.cache', 'ld.so.conf', 'ld.so.conf.d',
              'alternatives', 'ssl', 'ca-certificates', 'pki') + (('resolv.conf',) if net else ()):
        p = Path('/etc')/f
        if p.exists(): a += ['--ro-bind', str(p.resolve()), str(p)]
    a += ['--proc', '/proc', '--dev', '/dev', '--size', str(2**30), '--tmpfs', '/tmp',
          '--size', str(2**29), '--tmpfs', '/home', '--dir', '/home/box',
          '--bind' if writable else '--ro-bind', str(work), '/work']
    for h, d in rw: a += ['--bind', str(h), str(d)]
    for h, d in ro: a += ['--ro-bind', str(h), str(d)]
    for k, v in dict(PATH='/usr/local/bin:/usr/bin:/bin', HOME='/home/box', TMPDIR='/tmp', LANG='C.UTF-8',
                     CI='1', **(env or {})).items():
        a += ['--setenv', k, v]
    a += ['--chdir', '/work', '--', *argv]
    # bwrap itself also gets an empty environment, so nothing is readable from its /proc entry.
    code, out, err = run(a, '/', {'PATH': '/usr/bin:/bin'}, timeout, stdin, disk=work)
    if code and err.startswith(b'bwrap: '):
        raise Failed('sandbox could not start: ' + err.decode(errors='replace')[:300])
    return code, out, err

def wipe(path):
    """Delete a tree even if a test made parts of it unreadable."""
    path = Path(path)
    if not path.exists(): return
    os.chmod(path, 0o700)
    for d, dirs, _ in os.walk(path):          # fix children before os.walk tries to enter them
        for n in dirs:
            p = os.path.join(d, n)
            if not os.path.islink(p): os.chmod(p, 0o700)
    shutil.rmtree(path, ignore_errors=True)
