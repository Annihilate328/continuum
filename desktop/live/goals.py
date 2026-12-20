"""A draft can suggest one enrolled scope. Only a fresh, matching click may consume it."""
import re
import secrets
import stat
import time

import adaptive
import jobs
import oversight
import preset_checks
import store
import template_access as access
import workspaces as ws
from oversight import require

MODE='continuum.local.goal.v1'
SOURCE='Continuum · 单次自动执行'
CHOICE='本机控制台 · 点击自动执行'
DRAFT=re.compile('[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}')


def catalog(template):
    """Least data: inspect only deployed template paths, including any planned additions."""
    out=[]
    hidden=stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM | stat.FILE_ATTRIBUTE_REPARSE_POINT
    for name in template['inputs']+template['targets']['a']+template['targets']['b']:
        path=ws.source(name)
        require(name.startswith('desktop/live/'),'仅限当前项目的控制台源码和文档')
        for parent in path.relative_to(ws.ROOT).parents:
            require(not getattr((ws.ROOT/parent).lstat(),'st_file_attributes',0)&hidden,
                    '不能读取隐藏目录或重解析点')
        title=path.stem.replace('_',' ')
        try:
            info=path.lstat()
        except FileNotFoundError:
            require(name not in template['inputs'],'缺少本轮只读依据')
        else:
            require(not getattr(info,'st_file_attributes',0)&hidden,'不能读取隐藏文件或重解析点')
            if name in template['inputs'] and path.suffix=='.md':
                lines=ws.read(path).decode('utf-8-sig').splitlines()
                title=next((v[2:].strip()[:100] for v in lines[:12] if v.startswith('# ')),title)
        out.append(dict(path=name,title=title))
    return out


def suggest(goal,t):
    import goal_match
    require(t and type(t.get('rounds')) is int and 0<=t['rounds']<=1,
            '请先在项目管理里保存可修改的文件范围，返工最多一次。')
    result=goal_match.assess(goal,t,catalog(t))
    require(type(result) is dict and type(result.get('matched')) is bool and
            isinstance(result.get('reason'),str) and type(result.get('suggestions')) is list and
            all(isinstance(v,str) for v in result['suggestions']),'匹配结果不完整，需要人工核对。')
    return result


def ceiling(data,pid,revision,template,team=None):
    """Only a local ledger record may tighten a temporary template's turn ceiling."""
    limit=adaptive.limit(template) if team else 4+3*template['rounds']
    for e in data['events']:
        v=e['evidence']
        if (e['project_id']==pid and e['kind']=='permission' and e['task_id'] is None and
                e['id']>revision and type(v) is dict and v.get('type')=='local.goal.ceiling.v1'
                and v.get('template_event')==revision):
            require(type(v.get('max_turns')) is int and v['max_turns']>=(3 if team else 4),'请核对本组回合上限。')
            limit=min(limit,v['max_turns'])
    return limit


def rule(request,template,limit,team=None):
    if team:
        team=adaptive.options(team)
        require(type(limit) is int and 3<=limit<=adaptive.limit(template),'请核对本组回合上限。')
    else:
        require(template['targets'].get('b') and type(limit) is int and
                4<=limit<=4+3*template['rounds'],'单文件任务请使用自适应分工。')
    return dict(type=MODE,request=request,checks=preset_checks.options(template),
                max_turns=limit,automatic_close=True,**({'team':team} if team else {}))


def identity(request,goal):
    return dict(request_id=request,task_id='AUTO-'+request.replace('-','')[:12],
                title=' '.join(goal.split())[:68].strip(),goal=goal,expected_version=0)


def preview(server,cmd):
    import orchestrator
    team=adaptive.options(cmd['team']) if 'team' in cmd else None
    require(set(cmd)=={'project_id','goal','request_id'}|({'team'} if team else set()) and
            DRAFT.fullmatch(store._text(cmd,'request_id')),'请重新输入目标','invalid')
    pid=store._text(cmd,'project_id')
    goal=store._text(cmd,'goal')
    request=cmd['request_id']
    require(len(goal)<=1200 and goal==cmd['goal'] and pid==cmd['project_id'] and
            DRAFT.fullmatch(request),'请核对项目和目标，最多 1200 字','invalid')
    require(access.trusted(server.db,server.access) and pid==server.access.get('project_id'),
            '这个项目尚未开通自动开发。可以先登记任务，或者选择已开通的项目。')
    with server.gate,jobs._transaction(server.db) as db:
        now=time.monotonic()
        server.goal_tickets={k:v for k,v in server.goal_tickets.items() if v[0]>now and
                             v[1]['automation']['request']!=request}
        data=orchestrator.data_in(db)
        policy=access.policies(data).get(pid)
        require(policy and policy['root']==str(ws.ROOT),'当前项目不在自动执行范围内。')
        require(not oversight.global_hold(data['events'])['paused'],'已暂停全部新派发，请先恢复。')
        config=access.selected(access.template(data,pid),team)
        template=config['value']
        if template:
            access.check_template(template,policy)
            selection=suggest(goal,template)
        else:
            selection=dict(matched=False,reason='尚未设置开发模板。',suggestions=[])
        if not selection['matched']:
            import scope_proposal
            return dict(selection,revision=config['revision'],
                        proposal=scope_proposal.describe(data,pid,policy,config,goal))
        import project_memory
        context=project_memory.resolve(data,pid,team)
        preset_checks.protect_release(template)
        config_rule=rule(request,template,ceiling(data,pid,config['revision'],template,team),team)
        args=dict(identity(request,goal),project_id=pid)
        view=access.preview(data,args,policy,config,adaptive=bool(team))
        view['automation']=config_rule
        if context:
            view['context']=context
        require(len(server.goal_tickets)<64,'预览较多，请稍后再试。')
        ticket=secrets.token_urlsafe(32)
        server.goal_tickets[ticket]=(time.monotonic()+access.EXPIRY,view)
        start=dict(args,mode='development',files=template['inputs'],action='start',confirm_plan=True,
                   automatic=True,ticket=ticket)
        if team:
            start['team']=team
        return dict(selection,start=start,template=template,revision=config['revision'],context=context,
                    checks=config_rule['checks'],ttl=access.EXPIRY,models=view['models'],
                    max_turns=config_rule['max_turns'])


def bind(server,cmd,policy,config,current,data):
    """Inside launch transaction. A manual preview cannot be upgraded to an automatic one."""
    request=cmd['request_id']
    goal=store._text(cmd,'goal')
    require(cmd.get('automatic') is True and cmd['project_id']==server.access.get('project_id')
            and policy['root']==str(ws.ROOT) and DRAFT.fullmatch(request)
            and all(cmd.get(k)==v for k,v in identity(request,goal).items()),
            '自动执行必须使用原任务、项目和目标，请重新预览。','conflict')
    preset_checks.protect_release(config['value'])
    require(suggest(goal,config['value'])['matched'],'目标和文件范围已不一致，请重新预览。','conflict')
    team=adaptive.options(cmd['team']) if 'team' in cmd else None
    import project_memory
    context=project_memory.resolve(data,cmd['project_id'],team)
    if context:
        current['context']=context
    current['automation']=rule(request,config['value'],
        ceiling(data,cmd['project_id'],config['revision'],config['value'],team),team)
