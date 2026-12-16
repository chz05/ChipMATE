"""Generation-only synthetic archives for the legacy pair adapter."""
from concurrent.futures import Future
from pathlib import Path
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

import legacy_inputs as legacy
from legacy_inputs import pair


KEY = 'toy/identity'
HEADER = 'module TopModule(input a, output y);'
ITEM = dict(header=HEADER, question='Copy the input.')
RTL = HEADER+' assign y = a; endmodule'
REF = 'def step (s : List Nat) (i_a : Nat) : List Nat × List Nat := ([], [i_a])'


def done(value):
    future = Future()
    future.set_result(value)
    return future


class Backend:
    def __init__(self, key, text):
        self.key, self.text = key,text

    def submit(self, path, prompt, seed):
        payload = dict(model=pair.MODELS[self.key][0], seed=seed,
                       messages=[dict(role='user',content=prompt)],
                       chat_template_kwargs=dict(enable_thinking=False), **pair.PARAMS)
        pair.seal(path, dict(payload=payload, content=self.text, finish='stop',tokens=1))
        return done(self.text)


class Inline:
    def submit(self, fn, *args):
        return done(fn(*args))


class TestLegacyInputs(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ,{'LEAN_BIN':sys.executable}))
        self.enterContext(patch.object(legacy,'SIZES',{'toy':1}))
        self.enterContext(patch.object(pair,'public',return_value={KEY:ITEM}))

    def fixture(self, code=RTL, ref=REF, invert=False):
        q = ITEM['question']+'\n\nRequired module interface:\n'+HEADER
        backends = dict(verilog=Backend('Q','```verilog\n'+code+'\n```'),
                        lean=Backend('L','```lean\n'+ref+'\n```'))
        pair.ask_many(backends['verilog'], self.base/'first'/KEY, 'v',
                      pair.prompts.build_v_prompt(q,0,[],''),42)
        first = pair.candidate(self.base/'first',KEY,code)
        sig = pair.sim.stimuli(HEADER,42)
        vs = lambda text,x: ([dict(y=r['a']) for r in x.rows],None)
        rs = lambda lang,text,x: ([dict(y=r['a']^(int(invert) if i==0 else 0))
                                  for i,r in enumerate(x.rows)],None)
        initial = (sig,[code]*3,[done(vs(code,sig))]*3)
        with patch.object(pair.sim,'verilog',vs), patch.object(pair,'reference',rs):
            lean = pair.trace_arm(self.base,KEY,'lean',q,HEADER,initial,backends,Inline(),Inline())
        cfg = pair.config(pair.public(),True)
        for name,record in (('first',first),('lean',lean)):
            path = self.base/name/'manifest.json'
            pair.seal(path,dict(cfg,arm=name))
            pair.seal(path.with_name('frozen.json'),
                      dict(manifest_sha256=pair.sha(path), tasks={KEY:record}))

    def test_perfect_first(self):
        self.fixture()
        rows,stamp = legacy.load(self.base)
        self.assertEqual(len(rows[KEY]['candidates']),3)
        self.assertEqual(rows[KEY]['selected'],[0,0])
        self.assertEqual(rows[KEY]['code'],RTL)
        self.assertEqual(rows[KEY]['ref'],REF)
        self.assertEqual(rows[KEY]['rate'],1.)
        self.assertNotIn(str(self.base),json.dumps(stamp))
        self.assertEqual((rows,stamp),legacy.load(self.base))

    def test_positive_ties_keep_first(self):
        self.fixture(invert=True)
        rows,_ = legacy.load(self.base)
        self.assertEqual(rows[KEY]['selected'],[0,0])
        self.assertEqual([a['rate'] for a in rows[KEY]['candidates']],[.999]*9)

    def test_zeros_use_last_turn_winner(self):
        self.fixture(ref='')
        rows,_ = legacy.load(self.base)
        self.assertEqual(rows[KEY]['selected'],[2,2])
        self.assertEqual(rows[KEY]['rate'],0.)
        self.assertEqual(rows[KEY]['ref'],'')

    def test_no_submission_still_keeps_all_pairs(self):
        self.fixture(code='')
        rows,_ = legacy.load(self.base)
        self.assertIsNone(rows[KEY]['selected'])
        self.assertEqual(rows[KEY]['ref'],'')
        self.assertEqual([a['ref'] for a in rows[KEY]['candidates']],[REF]*9)

    def test_changed_repair_seed(self):
        self.fixture(invert=True)
        path = self.base/'lean'/KEY/'turn_1/r1.json'
        record = pair.read(path)
        record['payload']['seed'] += 1
        path.write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError,'Invalid prompt'):
            legacy.load(self.base)

    def test_changed_submission(self):
        self.fixture()
        (self.base/'lean'/KEY/'Design.sv').write_text(RTL+' ')
        with self.assertRaisesRegex(ValueError,'submitted bytes'):
            legacy.load(self.base)

    def test_orphan_generation(self):
        self.fixture()
        (self.base/'lean'/KEY/'turn_0/v0.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'Unaccounted'):
            legacy.load(self.base)

    def test_bad_hash(self):
        self.fixture()
        path = self.base/'lean'/KEY/'turn_0/0/check.json'
        record = pair.read(path)
        record['reference'] = '0'*64
        path.write_text(json.dumps(record))
        with self.assertRaisesRegex(ValueError,'Extraction mismatch'):
            legacy.load(self.base)


if __name__=='__main__':
    unittest.main()
