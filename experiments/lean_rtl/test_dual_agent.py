"""Small invented circuits only. Nothing in these tests opens a benchmark."""
from concurrent.futures import Future
import json
import os
from pathlib import Path
import tempfile
import unittest

import dual_agent as a
import dual_checks as c

HEADER = 'module TopModule(input a, input b, output y);'
ITEM = {'header': HEADER, 'question': 'Compute the exclusive OR of two one-bit inputs.'}
XOR = 'p_a ^^^ p_b'
AND = 'p_a &&& p_b'


def design(op):
    return '```verilog\n' + HEADER + f' assign y = a {op} b; endmodule\n```'


class Fake:
    def __init__(self, fault, judge):
        self.prompts = {}
        self.fault, self.judge = fault, judge

    def submit(self, path, prompt, seed):
        i = int(path.parent.name)
        self.prompts[i,path.stem] = prompt
        wrong = self.fault == 'SPEC' and not i
        if path.stem == 'rtl':
            text = design('&' if self.fault == 'RTL' and not i else '^')
        elif path.stem in ('spec','law'):
            text = AND if wrong else XOR
        elif path.stem == 'boundary':
            text = '[0,0,0,1]' if wrong else '[0,1,1,0]'
        elif path.stem.startswith('proof'):
            text = 'by decide +kernel'
        elif path.stem.startswith('judge'):
            text = json.dumps(dict(fault=self.judge, expected=1, reason='The inputs differ.'))
        else:
            raise AssertionError('Unexpected request')
        f = Future()
        f.set_result(text)
        return f


class DualTests(unittest.TestCase):
    def test_reject_goal_changes(self):
        sig = c.interface(ITEM)
        for answer in ('sorry', 'by admit', 'theorem verified : True := by trivial',
                       'decide +kernel\naxiom bypass : False'):
            with self.assertRaises(c.Invalid):
                c.tactic(sig, answer)

    def test_ambiguous_or_inconsistent_diagnosis(self):
        sig = c.interface(ITEM)
        w = dict(rtl={'y':0}, spec={'y':1})
        r = dict(fault='RTL', expected=1, reason='different inputs')
        for invalid in ['unreadable', json.dumps(r | dict(expected=0)),
                        json.dumps(r | dict(fault='SPEC',expected=0)), '{}']:
            self.assertEqual(a.decide(sig, w, {'L':json.dumps(r),'V':invalid}), 'AMBIGUOUS')

    def test_strict_equivalent_encodings(self):
        sig = c.interface(ITEM)
        for x in [1, [1], {'y':1}, [['y',1]]]:
            self.assertEqual(c.unpack_answer(sig,x),1)
        for x in [True, 2, [1,1], {'z':1}, [['y',0],['y',1]], [['y',2]]]:
            with self.assertRaises(c.Invalid):
                c.unpack_answer(sig,x)
        self.assertEqual(c.boundary_values(sig,'Expected.\n```json\n[0,1,1,0]\n```'),[0,1,1,0])
        with self.assertRaises(c.Invalid):
            c.json_answer('{"fault":"SPEC","fault":"RTL"}')

    def test_corners_and_domains(self):
        for w in [0,1,2,4,8,20]:
            sig = c.Interface([('d',w)] if w else [],[('o',1)],None)
            self.assertEqual(len(c.domain(sig)), (1 << w) if w <= 8 else 260)
            self.assertEqual(len(c.corners(sig)), min(1 << w, 4))
            self.assertTrue(all(r in c.domain(sig) for r in c.corners(sig)))

    @unittest.skipUnless(os.getenv('LIVEHD_EMITTER'), 'LiveHD backend required')
    def test_assign_and_rerun_only_the_blame_target(self):
        for initial, vote in [('RTL','RTL'), ('SPEC','SPEC'), ('RTL','SPEC')]:
            with self.subTest(initial=initial, vote=vote), tempfile.TemporaryDirectory() as tmp:
                agents = {'V':Fake(initial,initial), 'L':Fake(initial,vote)}
                record = a.run_task(Path(tmp),'xor',ITEM,agents)
                rows = record['history']
                self.assertEqual(rows[0]['importer'], 'livehd')
                self.assertIn('witness', rows[0])
                self.assertNotIn('def circuit',agents['L'].prompts[0,'spec'])
                self.assertEqual(agents['V'].prompts[0,'judge_V'],agents['L'].prompts[0,'judge_L'])
                if initial == vote:
                    self.assertEqual(record['status'],'proved')
                    self.assertEqual(rows[1]['requested'],[initial])
                    self.assertEqual(record['first'] == record['verified'],initial=='SPEC')
                else:
                    self.assertEqual(record['status'],'ambiguous')
                    self.assertIsNone(record['verified'])
                    self.assertEqual(len(rows),1)

    @unittest.skipUnless(os.getenv('DUAL_IMPORT') and os.getenv('LIVEHD_EMITTER'), 'backends required')
    def test_step(self):
        header = 'module TopModule(input clk, input reset, input d, output reg q);'
        code = header + "always @(posedge clk) if (reset) q <= 1'b0; else q <= d; endmodule"
        sig = c.interface({'header':header})
        with tempfile.TemporaryDirectory() as d:
            ys, _, name, _ = c.translate(Path(d),sig,code,a.routes(sig))
            self.assertEqual(name,'livehd_step')
            self.assertEqual(ys,[{'q':0 if x['reset'] else x['d']} for x in c.domain(sig)])
        with tempfile.TemporaryDirectory() as d, self.assertRaises(c.Invalid):
            c.translate(Path(d),sig,code.replace('posedge clk','posedge clk or posedge reset'),
                        a.routes(sig))
