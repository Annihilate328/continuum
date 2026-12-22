"""Immutable inputs and exclusive version directories for reviewed file deliveries."""
import os
from difflib import SequenceMatcher
from pathlib import Path

import creation_files as files
from oversight import require
import store
import workspaces as ws

INVALID_SOURCE = '原件名称或行号与指定版本不一致。'


def location(group):
    path = Path(group['root'])
    if 'parent' in group:
        number = group['edition']
        require(type(number) is int and 2 <= number <= 999999, '新版目录编号无效。')
        return path / ('v' + str(number))
    return path


def next_edition(data, project):
    """Do not list a project. Probe only the next ordinary version name."""
    project_id, root = project['id'], Path(project['root'])
    used = [e['evidence'].get('edition', 1) for e in data['events']
            if e['kind'] == 'creation.saved' and e['project_id'] == project_id]
    number = max(used, default=1) + 1
    for _ in range(128):
        if not os.path.lexists(root / ('v' + str(number))):
            require(number <= 999999, '没有可用的新版目录编号。')
            return number
        number += 1
    require(False, '新版目录连续被占用，请先核对原项目。')


def inputs(root, identity, names):
    """Bind an explicitly selected set in an existing project. Do not scan the project."""
    with files._tree(root, names):
        files.directory(str(root), identity, empty=False)
        items, size = [], 0
        for name in names:
            raw = ws.read(root / name)
            size += len(raw)
            require(size <= files.MAX_BYTES, '所选原件合计超过 384 KiB。')
            items.append(dict(name=name, size=len(raw), sha256=ws.digest(raw)))
    return dict(edition=1, event=None, task_id=None, identity=identity, files=items)


def originals(group):
    """Only reopen reviewed regular files. A sibling is never an implicit input."""
    parent = group['parent']
    require(parent['edition'] < group['edition'], '来源版本不匹配。')
    source = location(dict(root=group['root'], parent=True, edition=parent['edition'])) \
        if parent['edition'] != 1 else Path(group['root'])
    root, _ = files.directory(str(source), parent['identity'], empty=False)
    with files._pin(root):
        files.directory(group['root'], group['identity'], empty=False)
        files.directory(str(source), parent['identity'], empty=False)
        try:
            return files.verify_saved(root, parent['files'])
        except (OSError, store.StoreError) as exc:
            raise store.StoreError('blocked', '无法核对原件，文件或目录可能已更改。不会覆盖原件。') from exc


def materials(group):
    """Only the exact bytes checked by the previous sandbox or independent tester."""
    draft = group.get('draft')
    if not draft:
        return originals(group)
    uid, role = draft['uid'], draft['role']
    if role == 'build':
        index = draft.get('check')
        require(type(index) is int and index > 0 and draft.get('run_tests'), '自检底稿缺少来源。')
        return files.verify_saved(ws.directory(ws.base(uid) / f'check-{index}'), draft['files'], exact=True)
    require(role in ('test', 'review'), '草稿缺少独立检查。')
    folder = ws.directory(ws.base(uid) / f'create-{uid}-{role}' / 'candidate')
    return files.verify_saved(folder, draft['files'], exact=True)


def verify_target(group):
    if 'parent' not in group:
        files.directory(group['root'], group['identity'])
        return
    originals(group)
    require(not os.path.lexists(location(group)), '预定的新版目录已被占用，请保留现场，不会覆盖。')


def create_folder(group):
    """The parent stays pinned and mkdir is exclusive, even for a pre-existing empty folder."""
    root, _ = files.directory(group['root'], group['identity'], empty=False)
    with files._pin(root) as fd:
        verify_target(group)
        dest = location(group)
        if fd is None:
            dest.mkdir()
        else:
            os.mkdir(dest.name, mode=0o700, dir_fd=fd)
        return files.directory(str(dest))[1]


def candidates(steps):
    """A redo may present both intact versions to the same fresh checks."""
    current = steps['candidate']
    previous = steps.get('start', {}).get('feedback', {}).get('candidate')
    if previous and previous['digest'] != current['digest']:
        return [current, previous]
    return [current]


def selected(steps, digest=None):
    current = steps['candidate']
    locked = steps.get('saving', {}).get('digest')
    if not locked and digest is None:
        return current
    require(not locked or digest is None or digest == locked, '已确认的版本不能更换。')
    key = locked or (current['digest'] if digest is None else digest)
    choice = next((item for item in candidates(steps) if item['digest'] == key), None)
    require(choice is not None, '指定文件不属于本轮核验过的候选。')
    return choice


def check_state(steps, candidate):
    """Apply each check to one version, for both the viewer and the final save."""
    if candidate.get('checkpoint') or steps['candidate'].get('checkpoint'):
        return 'blocked'
    start = steps['start']
    feedback = start.get('feedback', {})
    earlier = candidate is not steps['candidate']
    check = (feedback if earlier else steps).get('verification')
    if start.get('run_tests') and ('test' not in steps or not check):
        return 'checking'
    if check and (check.get('passed') is not True or check.get('digest') != candidate['digest']):
        return 'blocked'
    for role in ('test', 'review'):
        if role in steps:
            report = steps[role]
            if (report.get('previous', {}) if earlier else report).get('verdict') != 'pass':
                return 'blocked'
    needs_test = not start.get('owner') or feedback.get('test', {}).get('verdict') == 'revise'
    if 'review' not in steps or (needs_test and 'test' not in steps):
        return 'checking'
    return 'reviewed'


def reviewable_previous(steps):
    # No fresh run on previous/. Its own run and this round's independent
    # test must both match before spending the last turn on acceptance.
    pair = candidates(steps)
    if len(pair) != 2 or 'review' in steps or steps.get('test', {}).get('previous', {}).get('verdict') != 'pass':
        return False
    if steps['start'].get('run_tests'):
        run = steps.get('verification', {})
        if run.get('passed') is not True or run.get('digest') != pair[0]['digest']:
            return False
        if not steps['start']['feedback'].get('verification'):
            return False
    return check_state(steps, pair[1]) == 'checking'


def checks(steps):
    choices = [selected(steps)] if 'saving' in steps else candidates(steps)
    return {c['digest']: check_state(steps, c) for c in choices}


def state(group, steps):
    target = location(group)
    if 'parent' in group:
        originals(group)
        if 'folder' not in steps:
            require(not os.path.lexists(target), '目录已出现，但缺少新建回执。请保留现场，不会写入。')
            return 'empty'
        ident = steps['folder']['identity']
    else:
        ident = group['identity']
    return files.delivery_state(str(target), ident, selected(steps)['manifest'])


def source_files(manifest):
    return [{k: item[k] for k in ('name','size','sha256')} for item in manifest]


def editing(group):
    return 'parent' in group or 'draft' in group or 'base' in group.get('feedback', {})


def working_copy(group, *, runtime=None):
    """Rebuild the exact reviewed revision independently of later edits on disk."""
    rid = 'create-' + group['uid'] + '-build'
    base = group.get('feedback', {}).get('base')
    folder = ws.base(group['uid']) / rid / ('previous' if base else 'original')
    source = base or (group.get('draft') or group['parent'])['files']
    return files.verify_saved(ws.archive_location(folder, runtime), source)


def rebuild(group, rows, *, runtime=None, joins=None):
    if not editing(group):
        return rows
    folder = 'previous' if group.get('feedback', {}).get('base') else 'original'
    return assemble(rows, working_copy(group, runtime=runtime), folder, joins=joins)


def assemble(rows, contents, folder='original', *, joins=None):
    """Copy whole numbered lines or append literal UTF-8. No template evaluation or commands."""
    require(type(rows) is list and 0 < len(rows) <= files.MAX_FILES, '缺少新版文件。')
    lines = {}
    out, size = [], 0
    for row in rows:
        require(type(row) is dict and set(row) == {'name', 'parts'}
                and type(row['name']) is str and type(row['parts']) is list and len(row['parts']) <= 2048,
                '新版文件片段不完整。')
        chunks = []
        if not row['parts']:
            require(row['name'] in contents, '只有同名原件才能整份复用。')
            raw = contents[row['name']]
            size += len(raw)
            require(size <= files.MAX_BYTES, '新版文件合计超过 384 KiB，未截断或写入。')
            chunks.append(raw.decode('utf8'))
        for part in row['parts']:
            require(type(part) is dict and set(part) == {'source', 'first', 'last', 'text'}
                    and type(part['source']) is str and type(part['text']) is str
                    and type(part['first']) is type(part['last']) is int, '新版文件片段格式有误。')
            name, a, b, value = (part[k] for k in ('source', 'first', 'last', 'text'))
            if name:
                # A reference may include the read-only workspace directory. Resolve only
                # against the pinned manifest, never on disk or across different versions.
                short = name.removeprefix(folder + '/')
                if short != name and short in contents:
                    require(name not in contents, '原件路径有歧义，请核对所选版本。')
                    name = short
                if name in contents and name not in lines:
                    lines[name] = contents[name].decode('utf8').splitlines(keepends=True)
                require(name in lines and 1 <= a <= b <= len(lines[name]) and value == '', INVALID_SOURCE)
                value = ''.join(lines[name][a-1:b])
            else:
                require(a == b == 0, '新增片段不能指定原件行号。')
            size += len(value.encode('utf8'))
            require(size <= files.MAX_BYTES, '新版文件合计超过 384 KiB，未截断或写入。')
            chunks.append(value)
        text = ''.join(chunks)
        if joins is not None and len(text) > 8192 and len(chunks) > 1:
            # Hints for targeted reads, never a diff or an acceptance criterion.
            line = 1
            anchors = []
            for chunk in chunks[:-1]:
                line += chunk.count('\n')
                if not anchors or line != anchors[-1]:
                    anchors.append(line)
                if len(anchors) == 48:
                    break
            joins[row['name']] = anchors
        out.append(dict(name=row['name'], text=text))
    return out


def revision_changes(previous, current, *, excerpts=False):
    """Compare already verified rows. No filenames or offsets come from the maker's report."""
    before = {r['name']: r['text'] for r in previous}
    after = {r['name']: r['text'] for r in current}
    result = {}
    remaining = 48  # Bound the whole navigation map, including multi-file rewrites.
    for name in dict.fromkeys([*after, *before]):
        if name not in before:
            result[name] = 'added'
        elif name not in after:
            result[name] = 'removed'
        elif before[name] == after[name]:
            result[name] = 'same'
        else:
            a = before[name].splitlines(keepends=True)
            b = after[name].splitlines(keepends=True)
            # Bound comparisons even for many repeated lines. Never present a partial map.
            if not remaining or max(len(a), len(b)) > 10000 or len(a) * len(b) > 2_000_000:
                result[name] = 'modified'
                continue
            matcher = SequenceMatcher(None, a, b, autojunk=False)
            spans = [[i+1, j-i, k+1, l-k] for op, i, j, k, l in matcher.get_opcodes() if op != 'equal']
            if len(spans) > remaining:
                result[name] = 'modified'
            else:
                remaining -= len(spans)
                result[name] = (spans, _hunks(matcher, a, b)) if excerpts else spans
    return result


def _hunks(matcher, a, b):
    """Unified line ranges, including removals, exact line endings and both sides of a move."""
    chunks = []
    for group in matcher.get_grouped_opcodes(3):
        _, i, _, k, _ = group[0]
        _, _, j, _, l = group[-1]
        chunks.append(f'@@ -{i+1 if j>i else i},{j-i} +{k+1 if l>k else k},{l-k} @@\n')
        for op, i, j, k, l in group:
            if op == 'equal':
                chunks.extend(' ' + line for line in a[i:j])
                continue
            for prefix, lines in (('-', a[i:j]), ('+', b[k:l])):
                for line in lines:
                    chunks.append(prefix + line)
                    if not line.endswith(('\r', '\n')):
                        chunks.append('\n\\ No newline at end of file\n')
    return ''.join(chunks)


def changes(group, manifest):
    if 'parent' not in group:
        return []
    prior = {row['name']: row['sha256'] for row in group['parent']['files']}
    new = {row['name']: row['sha256'] for row in manifest}
    results = [dict(name=name, change='added' if name not in prior else
                    'same' if prior[name] == value else 'modified') for name, value in new.items()]
    results.extend(dict(name=name, change='omitted') for name in prior if name not in new)
    return results
