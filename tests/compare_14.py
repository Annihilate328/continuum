"""Compare local 1.3 and the working candidate on the same synthetic SQLite ledger."""
from contextlib import closing
import hashlib
from io import BytesIO
import json
from pathlib import Path
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
BASE = 'a9ac9f5cd6a1f05e27bb4b180f37540860e662ea'
LIVE = Path('desktop/live')
ENTRY = Path('skills/continuum/SKILL.md')


def baseline(target, tag='v1.3', commit=BASE):
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=ROOT, timeout=45)
    if git('rev-parse',tag+'^{commit}').decode().strip() != commit:
        raise ValueError('Check local ' + tag)
    names = [n for n in git('ls-tree','-rz','--name-only',commit,'--',LIVE,'skills/continuum').decode().split('\0')
             if n and Path(n).parent in (LIVE,ENTRY.parent / 'scripts',ENTRY.parent)
             and (n.endswith('.py') or n.endswith('/LOCAL.md') or n==ENTRY.as_posix())]
    with ZipFile(BytesIO(git('archive','--format=zip',commit,'--',*names))) as z:
        for name in names:
            dest = target/name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(z.read(name))


def worker(folder, path):
    sys.path.insert(0, str(folder / LIVE))
    import observer
    import store
    if not path.exists():
        stamp = '2026-01-01T00:00:00Z'
        with closing(store._connect(path)) as db, db:
            db.execute('BEGIN')
            store._schema(db, initialize=True)
            for n in range(8):
                pid = 'p'+str(n)
                db.execute('INSERT INTO projects VALUES(?,?,?,?,?,?,?,?)',
                           (pid,pid,pid,pid,'active',1,stamp,stamp))
                db.executemany('INSERT INTO tasks VALUES(?,?,?,?,?,?,?)',
                               ((pid,str(i),str(i),'running',1,stamp,stamp) for i in range(500)))
    def measure():
        start = time.perf_counter()
        d, jobs = observer.snapshot(path)
        elapsed = (time.perf_counter()-start)*1000
        raw = json.dumps(d,sort_keys=True).encode()
        return elapsed, hashlib.sha256(raw).hexdigest(), len(d['tasks'])
    measure()
    readings = [measure() for _ in range(3)]
    if len({r[1:] for r in readings}) != 1 or readings[0][2] != 4000:
        raise ValueError('Snapshot changed')
    return dict(ms=[round(r[0],3) for r in readings], output=readings[0][1],
                skill_bytes=len((folder/ENTRY).read_bytes()), tokens=None)


def main(tmp):
    stable = tmp/'baseline'
    baseline(stable)
    result = {}
    for arm in ['stable','candidate','candidate','stable']*2:
        root = stable if arm=='stable' else ROOT
        sample = json.loads(subprocess.check_output(
            [sys.executable,'-I','-B','-X','utf8',__file__,root,tmp/'bench.db'],timeout=60))
        row = result.setdefault(arm,dict(sample,ms=[]))
        if sample['output'] != result['stable']['output']:
            raise ValueError('Different read model')
        row['ms'].extend(sample['ms'])
    for row in result.values():
        row['median_ms'] = statistics.median(row['ms'])
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    if len(sys.argv)==3:
        print(json.dumps(worker(Path(sys.argv[1]),Path(sys.argv[2]))))
    else:
        with TemporaryDirectory() as folder:
            main(Path(folder))
