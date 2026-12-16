"""Synthetic paired archives only. Model responses and both simulators are stubs."""
from concurrent.futures import Future
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import paired_audit as audit
from paired_audit import pair

TASK = 'test/counter'
HEADER = 'module Foo(input clk, input [1:0] x, output y);'
DATA = {TASK:dict(header=HEADER, question='Check a counter.')}


class Inline:
    def submit(self, func, *args):
        f = Future()
        f.set_result(func(*args))
        return f


class Backend:
    def __init__(self, role, model, empty):
        self.role, self.model, self.empty = role, model, empty

    def submit(self, path, prompt, seed):
        text = dict(verilog=HEADER+f' assign y = {seed}%2; endmodule',
                    python=f'class TopModule: seed = {seed}',
                    lean=f'def step := {seed}')[self.role]
        answer = '' if (self.role, seed) in self.empty else f'```{self.role}\n{text}\n```'
        payload = dict(model=pair.MODELS[self.model][0], messages=[dict(role='user',content=prompt)],
                       seed=seed, temperature=1., top_p=.95, max_tokens=4096)
        if self.model in ('L','Q'):
            payload['chat_template_kwargs'] = dict(enable_thinking=False)
        pair.seal(path,dict(payload=payload, content=answer, finish='stop',tokens=10))
        f = Future()
        f.set_result(answer)
        return f


class TestPairedAudit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.folder = self.out/'lean'/TASK
        for ctx in (patch.dict(os.environ, LEAN_BIN=__file__),
                    patch.object(pair,'public',return_value=DATA),
                    patch.object(pair,'space'),
                    patch.object(pair.sim,'verilog',return_value=([dict(y=0)]*1000,None)),
                    patch.object(pair,'reference',self.reference)):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.misses = [500,500,700, 600,500,900, 700,800,900]

    def reference(self, language, code, signal):
        n = 0 if language=='python' else self.misses[int(code.split()[-1])-51]
        if n is None:
            return None, 'reference failed'
        return [dict(y=int(i<n)) for i in range(1000)], None

    def build(self, empty=(), base=True):
        cfg = pair.config(DATA,base)
        services = {role:Backend(role,model,empty) for role,model in cfg['roles'].items()}
        rows = pair.trajectory(self.out,TASK,DATA[TASK],services,Inline(),Inline(),Inline())
        for arm in pair.ARMS:
            folder = self.out/arm
            pair.seal(folder/'manifest.json',dict(cfg,arm=arm))
            pair.seal(folder/'frozen.json',dict(manifest_sha256=pair.sha(folder/'manifest.json'),
                                                tasks={TASK:rows[arm]}))

    def mutate(self, file, modify, error):
        original = file.read_bytes()
        record = json.loads(original)
        modify(record)
        file.write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError, error):
            audit.audit(self.out)
        file.write_bytes(original)

    def test_first_maximum_and_shared_counts(self):
        self.build()
        info = audit.audit(self.out)
        self.assertEqual(info['calls'],18+6-3)
        self.assertEqual(info['tokens'],210)
        self.assertEqual(info['python']['perfect'],1)
        self.assertEqual(info['lean']['perfect'],0)
        self.assertEqual(pair.read(self.folder/'choice.json')['selected'],[0,0])
        self.assertEqual(info,audit.audit(self.out))

    def test_zero_uses_final_usable_turn_winner(self):
        self.misses = [1000]*9
        self.build(empty={('verilog',50)},base=False)
        info = audit.audit(self.out)
        self.assertEqual(info['lean']['all_zero'],1)
        self.assertEqual(info['lean']['no_reference_success'],0)
        self.assertEqual(pair.read(self.folder/'choice.json')['selected'],[1,2])

    def test_failure_is_distinct_from_zero_agreement(self):
        self.misses = [None]*9
        self.build(empty={('verilog',n) for n in (44,47,50)})
        info = audit.audit(self.out)
        self.assertEqual(info['lean']['no_reference_success'],1)
        self.assertEqual(info['lean']['r_failed'],6)
        self.assertEqual(info['lean']['no_design'],1)

    def test_shared_verilog_failures_and_mismatches(self):
        with patch.object(pair.sim,'verilog',return_value=(None, 'RTL failed')):
            self.build()
        info = audit.audit(self.out)
        self.assertEqual(info['python']['v_failed'],9)
        self.assertEqual(info['python']['r_failed'],0)
        self.mutate(self.folder/'turn_0/0/check.json',
                    lambda r:r['outcome'].update(sv_error='different'), 'first RTL error')
        def saved(v):
            return [dict(sv_error=None, mismatches=[dict(test=1,signal='y',verilog=v)])]
        with self.assertRaisesRegex(ValueError,'first RTL output'):
            audit.shared_verilog(saved(0),saved(1),self.folder)

    def test_changed_payload_or_extraction(self):
        self.build()
        self.mutate(self.folder/'turn_2/v2.json',
                    lambda row:row['payload']['messages'][0].update(content='wrong feedback'),'payload')
        self.mutate(self.folder/'turn_1/r0.json',lambda row:row['payload'].update(seed=0),'payload')
        self.mutate(self.folder/'turn_0/r1.json',lambda row:row.update(content='def step := 1'),'Extraction')
        self.mutate(self.out/'first'/TASK/'v1.json',lambda row:row.update(tokens=4097),'response')

    def test_invalid_evidence(self):
        self.build()
        check = self.folder/'turn_0/0/check.json'
        self.mutate(check,lambda r:r['outcome'].update(mismatched=250),'counts')
        self.mutate(check,lambda r:r['outcome']['mismatches'][0].update(inputs={}), 'example')
        self.mutate(check,lambda r:r['outcome']['mismatches'][0].update(verilog=1), 'example')

    def test_bad_freeze_and_claimed_design(self):
        self.build()
        self.mutate(self.out/'lean'/'manifest.json',lambda r:r.update(turns=4),'manifest')
        self.mutate(self.out/'lean'/'frozen.json',lambda r:r.update(tasks={}), 'task set')
        self.mutate(self.folder/'choice.json',lambda r:r.update(selected=[1,1]),'selection')
        self.mutate(self.out/'lean'/'frozen.json',lambda r:r['tasks'][TASK].update(best=.8),'selection')
        (self.folder/'Design.sv').write_text('another module')
        with self.assertRaisesRegex(ValueError,'submitted bytes'):
            audit.audit(self.out)

    def test_no_late_calls(self):
        self.build()
        later = self.out/'python'/TASK/'turn_1'
        later.mkdir()
        (later/'r0.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'Unaccounted file'):
            audit.audit(self.out)


if __name__ == '__main__':
    unittest.main()
