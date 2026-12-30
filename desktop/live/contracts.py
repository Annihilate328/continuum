"""Validate historical structured reports and independent review citations."""
import json

from oversight import require

PLANNER = 'gpt-6.3-astra'
WORKER = 'gpt-6.2-sol'
TEXT = {'type':'string'}
KEYS = ('a','b')


def obj(**fields):
    return dict(type='object',properties=fields,required=list(fields),additionalProperties=False)


def enum(*values):
    return dict(type='string',enum=list(values))


PROOF = dict(file=TEXT, line={'type':'integer'}, anchor=TEXT)
JUDGMENT = obj(verdict=enum('pass','revise','blocked'), reason=TEXT, **PROOF)


def shape(value,schema):
    kind=schema['type']
    if kind=='array':
        return type(value) is list and len(value)<=8 and all(shape(v,schema['items']) for v in value)
    if kind=='object':
        props=schema['properties']
        return (type(value) is dict and value.keys()==props.keys() and
                all(shape(value[k],props[k]) for k in props))
    if kind=='string':
        return isinstance(value,str) and len(value)<=1800 and '\0' not in value and (
            'enum' not in schema or value in schema['enum'])
    return type(value) is int


def parse(job,schema,*,access='readOnly'):
    receipts=job['receipts']
    require(job['status']=='completed' and job['thread_id'] and job['turn_id']
            and (receipts.get('sandbox',{}).get('write_denied') if access=='readOnly'
                 else receipts.get('sandbox',{}).get('main_denied'))
            and receipts.get('thread',{}).get('model')==job['model']
            and receipts.get('thread',{}).get('effort')=='high'
            and receipts.get('thread',{}).get('login')=='chatgpt'
            and receipts.get('thread',{}).get('sandbox')==access
            and receipts.get('sending') and receipts.get('started')
            and receipts.get('finished',{}).get('outcome')=='completed'
            and not receipts['finished'].get('reconciled'),'缺少有效的宿主结果或指定沙箱的执行凭据')
    try:
        value=json.loads(job['result'])
    except (TypeError,ValueError,RecursionError):
        require(False,'未取得可核对的结构化成果')
    require(shape(value,schema),'结构化成果不符合已下达的要求')
    return value


def proof(report,docs):
    path,line,anchor=(report[k] for k in PROOF)
    require(path in docs and 1<=line<=len(docs[path]) and len(anchor.strip())>=5
            and anchor.strip() in docs[path][line-1],'文件、行号或原文片段与核对版本不一致')


def review_schema(keys):
    return obj(summary=TEXT,**{k:JUDGMENT for k in keys})


def review(job,docs,keys=KEYS):
    value=parse(job,review_schema(keys))
    require(value['summary'].strip() and all(value[k]['reason'].strip() for k in keys),
            '独立验收须给出逐项理由和汇总结论')
    for k in keys:
        if value[k]['verdict']=='pass':
            proof(value[k],docs)
    return value
