"""Check actual project registration, source protection and preferences without a page or host."""
from pathlib import Path
import tempfile
from types import SimpleNamespace

from verify_creation import LIVE, ROOT, blocked
import agent_models
import chat_host
import local_folder
import observer
import creation_versions as versions


def check():
    # First delivery and subsequent edits can share a connection only at the same scope.
    def rules(**opts):
        policy = dict(source=None, save=True, fix=True, limit=5, run_tests=False)
        return chat_host.instructions(SimpleNamespace(**(policy | opts)))

    assert rules() == rules(source=1) == rules(source=2)
    assert len({rules(), rules(save=False), rules(fix=False), rules(limit=3), rules(run_tests=True)}) == 5
    with tempfile.TemporaryDirectory(prefix='continuum-view-') as td:
        base = Path(td).resolve()
        root = base / 'project'
        root.mkdir()
        path = base / 'control.db'
        assert not observer.read(path)['projects']
        add = dict(action='add', root=str(root), name='')
        pid = local_folder.register(path, add)['project']
        assert not list(root.iterdir())
        archive = root / 'README.md'
        original = (ROOT/'README.md').read_bytes()
        archive.write_bytes(original)
        assert local_folder.register(path, add) == dict(existing=True, project=pid)
        view = observer.read(path)
        assert not view['tasks'] and not view['detail']
        p, = view['projects']
        assert p['name'] == root.name and p['id'] == pid
        identity = dict(project_id=pid, created_at=p['created_at'])
        rename = dict(identity, action='rename', previous=p['name'], name=ROOT.name)
        assert local_folder.register(path, rename)['project'] == pid
        blocked(local_folder.register, path, rename)
        blocked(local_folder.register, path, dict(add, root=str(archive)))
        blocked(local_folder.register, path, dict(add, root=str(root.anchor)))
        blocked(local_folder.register, path, dict(add, goal=ROOT.name))
        blocked(local_folder.destination, path, dict(identity, receipt=0, action='view', index=0))
        blocked(local_folder.destination, path, dict(identity, receipt=0, action='open', root=str(base)))
        model = view['preference']
        context = view['policy']
        assert context['context']['mode'] == 'off'
        options = dict(identity, revision=context['revision'], context=dict(context['context'], mode='notice'))
        blocked(agent_models.update, path, dict(options, context=dict(options['context'], at=0)))
        account = agent_models.update(path, options)
        blocked(agent_models.update, path, options)
        chosen = {k: next(m for m in view['channels'] if m != v) for k, v in model['models'].items()}
        update = dict(identity, revision=model['revision'], models=chosen)
        changed = agent_models.update(path, update)
        blocked(agent_models.update, path, update)
        item = local_folder.register(path, dict(add, root=str(LIVE)))
        separate = observer.read(path, item['project'])
        assert separate['policy'] == context and separate['preference'] == model
        after = observer.read(path, pid)
        assert after['policy'] == account and after['preference'] == changed
        data, jobs = observer.snapshot(path)
        assert not jobs and not data['tasks'] and not data['flows'] and not data['queue']
        assert len(data['projects']) == 2 and next(p for p in data['projects'] if p['id'] == pid)['name'] == ROOT.name
        assert list(root.iterdir()) == [archive] and archive.read_bytes() == original
        assert versions.next_edition(data, p) == 2
        print('Registered empty and existing directories, renamed, isolated model and context preferences, '
              'rejected stale and unsafe inputs. No tasks, jobs or project edits.')


if __name__ == '__main__':
    check()
