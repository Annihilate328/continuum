"""Reproducible program-only bundle. Nothing is copied by recursive discovery."""
import hashlib
import io
import json
import re
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import server
from source_manifest import normalize
import workspaces as ws

MODULES = """
adaptive autonomy backup_delta backup_health brand_assets bridge checkpoint contracts coordination delivery development local_service
creation creation_check creation_contract creation_files creation_html creation_render creation_versions creation_motion project_trash
agent_models dialogue chat_host dialogue_relay observer project_tests project_links retry_policy
dispatch_queue goal_match goals git_workspace remote_display tracking_state git_inventory git_changes change_scope git_commit
git_targets push_refs git_recovery push_outcome home_approvals jobs launch local_folder local_release release_scope maintenance
memory_digest memory_scope orchestrator oversight portable preset_checks
project_inventory project_memory quality receipt_export resource_advice resource_pool resources share_monitor share_evidence
roadmap schedule_export server store team_load team_pacing team_rules
git_batch source_manifest startup_status restart_guard template_access template_migration scope_names scope_history scope_proposal
build_identity check_matrix release_checks workspace_index version_alignment workspace_package version_delta wait_metrics workspaces
""".split()
WEB = server.FILES
SKILL_MODULES = ('handoff', 'context_meter', 'dispatch', 'feedback', 'usage')
MANIFEST = 'CONTINUUM-MANIFEST.json'


def payloads():
    required = {k+'.py' for k in MODULES} | {'start.cmd'}
    for path,_ in WEB.values():
        if path=='../icons.js':
            continue
        if not re.fullmatch(r'[a-z][a-z0-9_]*\.(?:css|js|html)',path,re.ASCII):
            raise ValueError('Unrecognized web asset')
        required.add(path)
    files = {'desktop/live/'+name:ws.read(ws.source('desktop/live/'+name)
             if name!='start.cmd' else ws.directory(server.HERE)/'start.cmd') for name in required}
    files['desktop/icons.js']=ws.read(ws.directory(server.HERE.parent)/'icons.js')
    # Include the Skill's handoff helpers and their dependencies only at build time.
    folder = server.HERE if (ws.ROOT/MANIFEST).is_file() else ws.ROOT / 'skills/continuum/scripts'
    for module in SKILL_MODULES:
        name = module + '.py'
        files['desktop/live/'+name] = ws.read(ws.directory(folder) / name)
    # The runtime ships its guide at the root. Never substitute the repository README.
    guide=ws.read(ws.source('desktop/live/LOCAL.md'),optional=True)
    if guide is None:
        manifest=json.loads(ws.read(ws.ROOT/MANIFEST))
        if (type(manifest) is not dict or manifest.get('format')!='continuum-runtime-1'
                or type(manifest.get('files')) is not dict or 'README.md' not in manifest['files']):
            raise ValueError('便携清单缺少程序使用说明。')
        guide=ws.read(ws.ROOT/'README.md')
        if ws.digest(guide)!=manifest['files']['README.md']:
            raise ValueError('便携使用说明与清单不同，请从原包恢复。')
    files['README.md']=guide
    # The repository stores text with LF, including files authored with CRLF on Windows.
    # Only the generated Windows launcher intentionally has CRLF in the portable archive.
    files = {path:normalize(raw) for path,raw in files.items()}
    files['start.cmd']=b'@echo off\r\ncall "%~dp0desktop\\live\\start.cmd" %*\r\nexit /b %errorlevel%\r\n'
    forbidden = re.compile(rb'(?i)(?:[a-z]:[\\/](?:users|continuum)[\\/]|sk-[A-Za-z0-9_-]{22,}|'
                           rb'-----BEGIN [A-Z ]*PRIVATE KEY-----|[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12})')
    for name,content in files.items():
        if forbidden.search(content):
            raise ValueError('Check local content in '+name)
        if name.endswith('.py'):
            compile(content,name,'exec')
    manifest = dict(format='continuum-runtime-1',files={k:ws.digest(v) for k,v in files.items()})
    files[MANIFEST]=json.dumps(manifest,sort_keys=True,indent=2).encode()
    return files


def build():
    files=payloads()
    dest=io.BytesIO()
    with ZipFile(dest,'w',compression=ZIP_DEFLATED,compresslevel=9) as archive:
        for name in sorted(files):
            info=ZipInfo(name)
            info.create_system=0
            info.external_attr=0x20
            archive.writestr(info,files[name],compress_type=ZIP_DEFLATED,compresslevel=9)
    raw=dest.getvalue()
    with ZipFile(io.BytesIO(raw)) as archive:
        if archive.testzip() or archive.namelist()!=sorted(files) or any(
                archive.read(k)!=v for k,v in files.items()):
            raise ValueError('Bundle did not pass readback')
    return raw


def write():
    raw=build()
    digest=hashlib.sha256(raw).hexdigest()
    out=ws.directory(ws.ROOT/'records/live',create=True)/('Continuum-Windows-'+digest[:12]+'.zip')
    if not out.exists():
        with out.open('xb') as stream:
            stream.write(raw)
    ws.safe(out)
    if out.read_bytes()!=raw:
        raise ValueError('Existing file differs from the selected program release')
    return dict(file=out.name,sha256=digest,bytes=len(raw),entries=len(payloads()))


if __name__=='__main__':
    print(json.dumps(write()))
