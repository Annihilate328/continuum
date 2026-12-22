"""Host-selected, non-executing checks on sealed content. No user commands, paths or plugins."""
from pathlib import Path

import development
import node_runtime
import workspaces as ws
from oversight import require

EXTENSIONS = {'.js':'Node 语法', '.cjs':'Node 语法', '.py':'Python 编译',
              '.css':'CSS 分隔符和引用', '.md':'Markdown 文本'}
# Keep the mechanisms that enforce the click, sandbox, permissions and receipts behind manual review.
RESTRICTED = frozenset((
    'autonomy', 'bridge', 'contracts', 'delivery', 'development', 'dispatch_queue', 'exchange',
    'goal_match', 'goal_entry', 'goals', 'home_approvals', 'jobs', 'meter', 'operator_prompt',
    'orchestrator', 'oversight', 'node_runtime', 'preset_checks', 'projects', 'project_start', 'local_folder', 'resource_pool', 'resources',
    'revisions', 'server', 'store', 'template_access', 'workspaces', 'adaptive', 'team_rules',
    'team_editor', 'team_graph', 'maintenance', 'launch', 'portable', 'quality', 'project_memory',
    'release_checks', 'roadmap', 'verify_source', 'workspace_package'
))


def protect_release(template):
    # Apply at new preview, consumption and proposal time. Historical consent stays reproducible.
    for paths in template['targets'].values():
        for name in paths:
            require(Path(name).stem.casefold() not in ('build_identity', 'check_matrix', 'workspace_index', 'version_alignment'),
                    '整版验收机制需分步核对，不能使用自动写入。')


def options(template):
    result={}
    node = None
    for paths in template['targets'].values():
        for name in paths:
            path=Path(name)
            suffix=path.suffix.lower()
            require(path.stem.casefold() not in RESTRICTED and suffix in EXTENSIONS,
                    '这项改动涉及控制台权限或缺少预设检查，请改用分步开发并人工核对。')
            if suffix in ('.js','.cjs') and node is None:
                node = node_runtime.locate(template.get('root'))
            result[name]=EXTENSIONS[suffix]
    return result


def css_structure(text):
    """Lexical check only, intentionally not a CSS validator or a browser."""
    stack=[]
    close={'{':'}','(':')','[':']'}
    quote=None
    blocks=0
    i=0
    while i<len(text):
        c=text[i]
        if c=='\\':
            i+=2
            continue
        if quote:
            if c==quote:
                quote=None
            elif c in '\r\n':
                return False
        elif text.startswith('/*',i):
            j=text.find('*/',i+2)
            if j<0:
                return False
            i=j+2
            continue
        elif c in '"\'':
            quote=c
        elif c in close:
            stack.append(close[c])
            blocks+=int(c=='{')
        elif c in '})]' and (not stack or stack.pop()!=c):
            return False
        i+=1
    return blocks>0 and not stack and quote is None


def check(name,raw,*,root=None):
    body=raw.decode('utf-8-sig')
    require(body.strip() and '\0' not in body,'交付内容为空或格式不符 · '+name)
    suffix=Path(name).suffix.lower()
    if suffix=='.py':
        development.bytes_check(raw,name)
    elif suffix in ('.js','.cjs'):
        node_runtime.syntax(name, raw, False if suffix == '.cjs' else None, root=root)
    elif suffix=='.css':
        require(css_structure(body),'CSS 括号、字符串或注释未通过检查 · '+name)
    else:
        require(suffix=='.md','没有该文件的预设检查 · '+name)


def run(db,flow):
    dev=flow['development']
    checks=options(dev)
    merged=development.proposal(db,flow)
    require(development.fingerprint(merged)==dev['reviewed_sha256'],'联合候选与验收不匹配')
    receipts=[]
    for key in flow['branches']:
        items=dev['changes'][key]
        require(items,'未发现分支成果')
        for item in items:
            path=item['path']
            require(path in dev['targets'][key] and path in checks and
                    item['after']==ws.digest(merged[path]),'交付的文件和摘要与预设范围不一致')
            check(path,merged[path],root=dev.get('root'))
            receipts.append(dict(branch=key,path=path,check=checks[path],sha256=item['after']))
    return receipts
