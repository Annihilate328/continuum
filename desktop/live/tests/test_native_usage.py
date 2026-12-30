"""Synthetic metadata only. No live host, existing records or message content."""
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import native_usage as meter
import store


def uid():
    return str(uuid4())


def event(kind, **kw):
    return json.dumps(dict(timestamp='2026-01-01T00:00:00Z', type='event_msg',
                           payload=dict(type=kind, **kw))).encode()+b'\n'


def count(n=1):
    return dict(zip(meter._KEYS, [v*n for v in [100,80,15,5,115]]))


def update(n):
    return event('token_count', info=dict(total_token_usage=count(n), last_token_usage=count()))


class Usage(unittest.TestCase):
    def setUp(self):
        self.turns = [dict(id=uid(), startedAt=1767225600, durationMs=500, status='completed') for _ in range(2)]
        self.a, self.b = [event('task_started', turn_id=t['id']) for t in self.turns]

    def test_replay_inherited_events_and_longer_session(self):
        data = event('task_started',turn_id=uid())+update(1)+self.a+update(1)*2+self.b+update(2)+update(3)
        turns, total = meter.samples(BytesIO(data), self.turns, 345)
        self.assertEqual([t['events'] for t in turns], [1,2])
        self.assertEqual(total, dict(zip(meter.usage.TOKENS,[300,240,45,15,345])))
        self.assertEqual(total['totalTokens']-total['cachedInputTokens'],105)

    def test_invalidated_or_gapped(self):
        for data in (self.a+update(1)+self.b+update(1), self.a+update(2)+self.b+update(3),
                     self.b+update(1)+self.a+update(2), self.a+update(1)+self.a+update(2),
                     self.a+update(1)+event('thread_rolled_back')+self.b+update(2),
                     self.a+event('context_compacted')+update(1)+self.b+update(2),
                     self.a+update(1)+self.b+update(2)[:-1], self.a+update(1)+self.b+update(2)+update(3)):
            with self.assertRaises(store.StoreError):
                meter.samples(BytesIO(data), self.turns, 230)

    def test_overlapping_interval_counted_once(self):
        spans = [dict(start=a,end=b) for a,b in [(5,24),(7,16),(8,13),(21,23),(31,36)]]
        self.assertEqual(meter.timeline(spans),(11,7))
        self.assertEqual(meter.timeline([]),(0,0))

    def test_full_chain_and_incomplete_snapshot(self):
        row = dict(owner=uid(), status='completed',transfers=[],acceptance=dict(retries=1))
        agents = {}
        receipts = []
        for i, (key, start, end) in enumerate([('',0,100),('a',1,30),('b',5,40),('c',45,95)]):
            t = dict(assignment=key,start=start,end=end,turn=uid(),tokens=dict(zip(meter.usage.TOKENS,count().values())))
            thread = uid() if key else row['owner']
            receipts.append(dict(thread=thread,turns=[t],session='observed',effort='low'))
            if key:
                agents[key] = dict(nodeKey=key,edges=['a'] if i==3 else [],thread=thread,retryOf='b' if i==3 else None)
        e = dict(kind=meter.KIND,source=meter.SOURCE,evidence=dict(records=receipts,complete=True))
        meter.project(row,{},[e,e],agents)
        a = row['analysis']
        meter.project(row,{},[e,dict(kind='task.correct',source='',evidence={})],agents)
        self.assertFalse(row['analysis']['complete'])
        self.assertEqual((a['total'],a['lead'],a['uncached'],a['retryCost']),(460,115,140,115))
        self.assertEqual((a['overlap'],a['gap'],a['chain']),(25,5,['b','c']))
        self.assertEqual(agents['c']['sessionModel'],'observed')
        self.assertIsNone(agents['c']['model'])
        agents['b']['parentKey']='a'
        meter.project(row,{},[e],agents)
        self.assertEqual(row['analysis']['mode'], 'other')
        receipts.append(receipts[-1])
        meter.project(row,{},[e],agents)
        self.assertFalse(row['analysis']['complete'])
        self.assertNotIn('total',row['analysis'])
        receipts.pop()
        e['evidence']['complete']=False
        meter.project(row,{},[e],agents)
        self.assertEqual(row['analysis']['coverage'],'partial')
        self.assertNotIn('total',row['analysis'])
