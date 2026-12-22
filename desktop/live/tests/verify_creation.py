"""Check real repository files through the empty-folder save path. No host or fake replies."""
from pathlib import Path
import argparse
import hashlib
import sys
import tempfile
from unittest.mock import patch

LIVE = Path(__file__).resolve().parents[1]
ROOT = LIVE.parents[1]
sys.path.insert(0, str(LIVE))
sys.dont_write_bytecode = True

import creation_files as files
import creation_render
import portable
import store


def blocked(func, *args):
    try:
        func(*args)
    except store.StoreError:
        return
    raise AssertionError('Expected refusal: ' + func.__name__)


def actual(paths):
    rows = []
    for p in paths:
        assert not p.is_symlink() and p.is_file()
        rows.append(dict(name=p.name, text=p.read_bytes().decode('utf8')))
    manifest = files.candidates(rows, [v['name'] for v in rows])
    assert [hashlib.sha256(p.read_bytes()).hexdigest() for p in paths] == [m['sha256'] for m in manifest]
    return rows, manifest


def check(render=False):
    paths = [ROOT / 'README.md', ROOT / 'docs/images/continuum-mark.svg',
             LIVE / 'creation_files.py', LIVE / 'monitor.js', LIVE / 'monitor.css', LIVE / 'monitor.html']
    rows, manifest = actual(paths)
    first = paths[0].name
    for bad in ([first, first.lower()], ['../' + first], ['/' + first], ['.' + first],
                [first + ':extra'], ['CON.md'], ['file.exe'], ['x..txt'], [first + ' '], [], None):
        blocked(files.names, bad)
    blocked(files.candidates, rows, [p.name for p in reversed(paths)])
    blocked(files.candidates, rows, [first])
    blocked(files.directory, str(ROOT))
    with tempfile.TemporaryDirectory(prefix='continuum-files-') as folder:
        p = Path(folder).resolve()
        dst, other = p / '交付目录', p / '另一目录'
        dst.mkdir()
        other.mkdir()
        path, identity = files.directory(str(dst))
        assert dst == path
        blocked(files.directory, str(other), identity)
        blocked(files.save, str(other), identity, rows, manifest)
        blocked(files.save, str(dst), identity, rows, manifest[::-1])
        assert not list(other.iterdir()) and not list(dst.iterdir())
        if render:
            # Use the real production path. Rendering mutates the ledger manifest.
            preview = LIVE / 'tests'
            with tempfile.TemporaryDirectory(dir=preview) as temp:
                snapshots = Path(temp).resolve() / 'snapshots'
                before = set(p.iterdir())
                with patch.object(tempfile, 'tempdir', str(p)):
                    creation_render.make(snapshots, rows, manifest)
                assert set(p.iterdir()) == before, 'Browser profile left behind'
                views = list(creation_render.pictures(snapshots, manifest))
                assert len(views) == 2 and all(len(png) > 100 and png[1:4] == b'PNG' for _, _, png in views)
                assert {rows[i]['name'] for i, _, _ in views} == {paths[1].name, paths[-1].name}
                for _, picture, _ in views:
                    assert picture.read_bytes().startswith(b'\x89PNG')
                files.verify_manifest(rows, manifest)
        assert files.delivery_state(str(dst), identity, manifest) == 'empty'
        files.save(str(dst), identity, rows, manifest)
        assert files.delivery_state(str(dst), identity, manifest) == 'identical'
        actual_bytes = {f.name: f.read_bytes() for f in paths}
        assert {f.name: f.read_bytes() for f in dst.iterdir()} == actual_bytes
        blocked(files.save, str(dst), identity, rows, manifest)
        assert {f.name: f.read_bytes() for f in dst.iterdir()} == actual_bytes
        assert not list(other.iterdir())
        # A partial set, different contents, an unrelated file and a changed
        # directory must all be left alone. Use only actual source bytes.
        _, alt_id = files.directory(str(other))
        (other / first).write_bytes(actual_bytes[first])
        blocked(files.delivery_state, str(other), alt_id, manifest)
        blocked(files.delivery_state, str(other), identity, manifest)
        for item in paths[1:]:
            (other / item.name).write_bytes(actual_bytes[first])
        blocked(files.delivery_state, str(other), alt_id, manifest)
        (other / 'guide.md').write_bytes(actual_bytes[first])
        blocked(files.delivery_state, str(other), alt_id, manifest)
        assert all(item.read_bytes() == actual_bytes[first] for item in other.iterdir())
        raw = portable.payloads()[portable.MANIFEST]
        checks = files.candidates([dict(name=portable.MANIFEST, text=raw.decode())], [portable.MANIFEST])
        assert checks[0]['sha256'] == hashlib.sha256(raw).hexdigest()
        link = p / 'target-link'
        try:
            link.symlink_to(other, target_is_directory=True)
        except OSError:
            pass
        else:
            blocked(files.directory, str(link))
        blocked(files.verify_manifest, rows, manifest[::-1])
    print('Exact bytes for', ', '.join(p.suffix for p in paths), 'and checked portable JSON.')
    print('Bound directory identity, exclusive writes, extension, manifest and collision checks passed.')
    if render:
        print('Edge rendered both real inputs. Saved all six with preview metadata and verified recovery checks.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--render', action='store_true')
    check(parser.parse_args().render)
