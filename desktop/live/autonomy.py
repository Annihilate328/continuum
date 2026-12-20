"""Drive only an in-memory, clicked workflow. Never infer permission from model output."""
import adaptive
import contracts
import development as dev
import goals
import jobs
import oversight
import preset_checks
import store
import template_access
import workspaces as ws
from oversight import require


def enabled(flow):
    a=flow.get('autonomy')
    return bool(a and a.get('state')=='active' and not flow['paused'] and not flow.get('team',{}).get('waiting'))


def register(db,f,cmd):
    receipt=store._event(store._require(db,'events',id=f['development']['event']))
    rule=receipt['evidence']['automation']
    require(receipt['source']==goals.CHOICE and
            rule==goals.rule(cmd['request_id'],f['development'],rule['max_turns'],rule.get('team')),
            '未取得当前任务的自动执行回执')
    f['autonomy']=dict(state='active',policy=rule,at=receipt['recorded_at'])
    if rule.get('team'):
        adaptive.initialise(f)


def check(db,server,f,*,directed=False):
    import orchestrator as flow
    import resources
    data=flow.data_in(db)
    pid=f['project_id']
    d=f['development']
    if directed:
        require(f.get('team') and d.get('correction') and f['phase']=='integrating' and not f['paused']
                and f['autonomy']['state']=='manual' and f['autonomy']['takeover'] in ('integrate','recover')
                and d['used_rounds']==d['rounds']==2,'定向修订必须由主控确认集成。')
    else:
        require(enabled(f) and f['id'] in server.permits and 0<=d['used_rounds']<=d['rounds']<=1,
                '本次自动执行已暂停或授权有变。')
    require(pid==server.access.get('project_id') and ws.root_of(f)==ws.ROOT,'本机项目授权有变。')
    dev.authorized(server,f,data)
    receipt=store._event(store._require(db,'events',id=d['event']))
    rule=f['autonomy']['policy']
    scope=receipt['evidence']['scope'] if directed else d
    require(receipt['source']==goals.CHOICE and receipt['evidence'].get('automation')==rule
            and rule==goals.rule(rule['request'],scope,goals.ceiling(data,pid,d['template_event'],scope,rule.get('team')),rule.get('team'))
            and receipt['evidence']['scope']['goal']==f['goal']
            and receipt['evidence']['baselines']==d['base']
            and template_access.template(data,pid)['revision']==d['template_event'],
            '自动执行依据已变化。')
    require(not any(r['state']=='held' and r['project_id']==pid for r in resources.records(db)),
            '项目有未完成的本地写入，请先核对。')
    contracts.inputs(f)
    if not (directed and d.get('resumes')):
        dev.unchanged(f)
    runs=jobs.read(db)
    by_id={j['request_id']:j for j in runs}
    for node in f['nodes'].values():
        gate=flow.preflight(server,data,runs,pid,node['task_id'],node['model'],scope=d,enqueue=True)
        require(not gate,gate)
    sealed=[by_id[r] for n in f['nodes'].values() for r in n['jobs'] if r in by_id]
    require(len(sealed)<=adaptive.approved_turns(f) and all(j['status']=='completed' for j in sealed)
            and all(len({j[k] for j in sealed if j[k]})==len(sealed) for k in ('turn_id','thread_id')),
            '回合未完整结束，或独立执行证据不完整。')
    plan=by_id[dev.latest(f,'plan')]
    dev.ensure_job(plan,False,f['nodes']['plan']['model'])
    if f.get('team'):
        adaptive.verify_plan(f,plan)
    else:
        value=contracts.plan(plan,automatic=True)
        require(f['summary']==value['summary'] and all(f['branches'][k]==value[k] for k in contracts.KEYS),
                '规划与当前分工不一致。')
    if f['phase']!='confirm':
        for k in adaptive.workers(f):
            require(dev.writer_result(by_id[dev.latest(f,k)],f,k)==f['reports'][k],'分支回执不一致。')
        if f.get('team'):
            adaptive.verify_handoffs(db,f)
        review=by_id[dev.latest(f,'review')]
        require(dev.review_artifacts(db,f,review)==f['review'],'独立验收与候选版本不符。')
    return sealed


def next_step(db,server,f):
    """One durable transition. File publication happens only AFTER the intent commits."""
    import orchestrator as flow
    runs=check(db,server,f)
    a=f['autonomy']
    d=f['development']
    if f['phase']=='confirm':
        a['planned_at']=jobs._now()
        f.update(phase='working',reason='')
        return 'auto_plan'
    require(f['phase']=='decision','需要核对当前阶段。')
    review=f['review']
    keys=adaptive.workers(f)
    blocked=[review[k]['reason'] for k in keys if review[k]['verdict']=='blocked']
    require(not blocked,'独立验收受阻，请决定下一步。'+' '.join(blocked)[:420])
    fix=[k for k in keys if review[k]['verdict']=='revise']
    if fix:
        require(d['used_rounds']<min(1,d['rounds']),'本次可用的返工次数已用完，请查看独立验收意见。')
        dirty=adaptive.affected(f,fix)
        require(len(runs)+len(dirty)+1<=a['policy']['max_turns'],
                '完整返工和独立重验会超出本次授权的回合数，请核对意见后决定。')
        reason='；'.join(k.upper()+' 支 · '+review[k]['reason'][:400] for k in fix)
        key=fix if f.get('team') else 'both' if len(fix)==2 else fix[0]
        flow.return_work(db,f,key,reason)
        a['revision']=flow.event(db,f,f['task_id'],'flow.feedback',
                                 dict(node=key,reason=reason),goals.SOURCE)['id']
        return 'return'
    require(all(review[k]['verdict']=='pass' for k in keys),'未通过独立验收。')
    a['checks']=preset_checks.run(db,f)
    a['usage']=flow.measured(runs)
    a['checked_at']=jobs._now()
    reason='已核对各分支停写、预设检查、独立验收及联合摘要，按本次授权集成本机。'
    dev.intent(db,server,f,dict(action='integrate',sha256=d['reviewed_sha256'],reason=reason))
    return 'integrate'


def manual_check(db,server,f):
    """Recheck a separately authorized repair before the operator's explicit integration."""
    import orchestrator as flow
    runs=check(db,server,f,directed=True)
    require(len(runs)==adaptive.approved_turns(f),'定向回合没有完整交回。')
    f['autonomy'].update(checks=preset_checks.run(db,f),usage=flow.measured(runs),checked_at=jobs._now())


def delivered(db,f,source=goals.SOURCE):
    """Finalize after verified readback in the same transaction as branch closure."""
    import orchestrator as flow
    a=f['autonomy']
    d=f['development']
    result=d['integration']
    require(result['verified'] and result['sha256']==d['reviewed_sha256'] and
            {x['path']:x['after'] for x in result['files']}==
            {x['path']:x['sha256'] for x in a['checks']} and not dev.conflicts(f,after=True),
            '主工程读回与验收结论不一致，保留现场。')
    record=dict(workflow=f['id'],goal=f['goal'],sha256=result['sha256'],files=result['files'],tier='branch',
                checks=a['checks'],usage=a['usage'],review=dev.latest(f,'review'),
                summary=f['review']['summary'],integrated=result['at'],template=d['template_event'])
    delivery=flow.event(db,f,f['task_id'],'goal.delivered',record,source)
    t=store._require(db,'tasks',project_id=f['project_id'],id=f['task_id'])
    require(t['status']=='running','主任务已暂停，保留现场。')
    e=store.apply_in(db,dict(action='task.transition',source=source,project_id=f['project_id'],
                     task_id=f['task_id'],expected_version=t['version'],status='completed',
                     evidence=dict(delivery=delivery['id'],workflow=f['id'],sha256=result['sha256'])))['event']
    a.update(state='delivered',delivery=delivery['id'],closed=e['id'],at_end=e['recorded_at'],branch_only=True)
    f['reason']=('主控确认集成。' if source!=goals.SOURCE else '')+'分支已通过独立验收和预设检查，已集成并回读。整版交付另核功能结果。'
