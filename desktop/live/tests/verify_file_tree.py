"""Real project trees. Optional no-network sandbox checks never start a viewer or Agent."""
import argparse
import os
from pathlib import Path
import tempfile

from verify_creation import LIVE, ROOT, blocked, files
import creation_versions as versions
import workspaces as ws
import bridge
from contextlib import closing
import local_service
import project_tests


PY = ['tests/test_usage.py', 'skills/continuum/scripts/usage.py']
NODE = ['desktop/live/' + n for n in (
    'monitor.css', 'monitor.js', 'monitor.html', 'monitor_graph.js', 'tests/monitor.test.cjs')]


def bundle(paths):
    rows = [dict(name=p, text=(ROOT / p).read_bytes().decode('utf8')) for p in paths]
    return rows, files.candidates(rows, paths)


def check():
    for paths in (['src/../file.js'], ['docs//a.md'], ['lib/CON/x.py'], ['.git/config.md'],
                  ['src./x.py'], ['src /x.py'], ['x/a.md','X/b.md'], ['文档/Ａ.md','文档/A.md'],
                  ['x/b.md','x/b.md/a.md'], ['a.js/index.js','a.js'], ['a\\b.py'], ['C:/a.py'],
                  ['a/' * 8 + 'x.py'], ['tests/aux.exe.md'], ['x/y.md:stream'], ['.private/x.md']):
        blocked(files.names, paths)
    rows, manifest = bundle(PY + NODE)
    blocked(project_tests.suite, PY + NODE)
    assert project_tests.entries(['a/test_one.py', 'b/test_one.py'])[0] == ['a/test_one.py', 'b/test_one.py']
    with tempfile.TemporaryDirectory(prefix='continuum-input-') as tmp:
        root = Path(tmp).resolve()
        _, identity = files.directory(str(root))
        files.save(str(root), identity, rows, manifest)
        assert files.delivery_state(str(root), identity, manifest) == 'identical'
        parent = versions.inputs(root, identity, PY)
        group = dict(root=str(root), identity=identity, parent=parent, edition=2)
        raw = versions.originals(group)
        assert raw == {p:(ROOT / p).read_bytes() for p in PY}
        edits = [dict(name=p, parts=[]) for p in PY]
        assert versions.assemble(edits, raw) == rows[:len(PY)]
        blocked(versions.assemble, [dict(name=NODE[0], parts=[])], raw)
        first = dict(source=PY[0], first=1, last=1, text='')
        def fragment(path):
            return [dict(name=PY[0], parts=[dict(first, source=path)])]
        expected = versions.assemble(fragment(PY[0]), raw)
        for folder in ('original', 'previous'):
            path = folder + '/' + PY[0]
            assert versions.assemble(fragment(path), raw, folder) == expected
            blocked(versions.assemble, fragment(path), {**raw, path:raw[PY[1]]}, folder)
            blocked(versions.assemble, fragment(path), raw, 'previous' if folder == 'original' else 'original')
            blocked(versions.assemble, fragment(folder + '/../' + PY[0]), raw, folder)
        blocked(versions.assemble, fragment('original/' + NODE[0]), raw)
        extra = root / 'tests' / 'unselected.md'
        extra.write_bytes((ROOT / 'README.md').read_bytes())
        assert versions.originals(group) == raw
        blocked(files.delivery_state, str(root), identity, manifest)
        added = dict(name='docs/Guide.md', text=extra.read_bytes().decode('utf8'))
        next_rows = rows[:len(PY)] + [added]
        updated = files.candidates(next_rows, PY + [added['name']])
        target = versions.location(group)
        target_id = versions.create_folder(group)
        files.save(str(target), target_id, next_rows, updated)
        assert files.delivery_state(str(target), target_id, updated) == 'identical'
        assert versions.originals(group) == raw
        blocked(files.save, str(target), target_id, next_rows, updated)
        (target / PY[0]).write_bytes(raw[PY[1]])
        blocked(files.delivery_state, str(target), target_id, updated)
        os.link(root / PY[0], root / 'linked.py')
        blocked(versions.originals, group)
        try:
            (root / 'alias').symlink_to(root / 'tests', target_is_directory=True)
        except OSError:
            pass
        else:
            blocked(versions.inputs, root, identity, ['alias/test_usage.py'])
    print('Nested paths, exact tree, selected inputs, reuse, collisions, links, edition and byte checks passed.')


def write_boundary():
    with tempfile.TemporaryDirectory(dir=LIVE / 'tests') as tmp:
        base = Path(tmp).resolve()
        env = ws.Environment(base/'own', base/'peer')
        for folder in (env.folder, env.peer):
            ws.materialize(folder, {ws.PROBE: ws.read(ws.source(ws.PROBE))})
        with closing(bridge.Channel(local_service.installed_codex(), env.folder)) as client:
            bridge.initialize(client)
            proof = ws.verify_write(client, env)
        assert proof['protected_count'] == 3 and proof['main_denied'] and proof['peer_denied']
        print('Write confined to disposable copy. Peer and two primary files protected.')


def sandbox():
    for paths in (PY, NODE):
        rows, manifest = bundle(paths)
        with tempfile.TemporaryDirectory(dir=LIVE / 'tests') as tmp:
            folder = Path(tmp).resolve()
            for row in rows:
                path = folder / row['name']
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(row['text'].encode('utf8'))
            result = project_tests.run(local_service.installed_codex(), folder, manifest)
            print(result['evidence'])
            assert result['passed'] and result['tests'] > 0
            assert result['files'] == project_tests.suite(paths)[1]
            (folder / paths[0]).write_bytes((ROOT / 'README.md').read_bytes())
            blocked(project_tests.run, None, folder, manifest)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--sandbox', action='store_true')
    cli.add_argument('--write-boundary', action='store_true')
    args = cli.parse_args()
    check()
    if args.write_boundary:
        write_boundary()
    if args.sandbox:
        sandbox()
