"""Tests use only fictional specifications and synthetic input ports."""
from itertools import product
from unittest import TestCase
import examples_bank as bank
import examples_state as state
import examples_temporal as temporal
from dual_checks import Interface
from pathlib import Path
import tempfile


class Lessons(TestCase):
    def test_checked_examples(self):
        self.assertTrue(bank.test_lessons())
        p=state.PRISM
        inputs=list(p.ports)
        xs=list(product(*(range(1<<w) for _,w in inputs)))
        rows=[dict(zip((n for n,_ in inputs),x)) for x in xs]
        out,err=bank.kernel.evaluate(inputs,[('packed',p.size)],p.lean,rows)
        self.assertIsNone(err)
        self.assertEqual([x['packed'] for x in out],[p.expected(*x) for x in xs])

    def test_exclude_close_draft(self):
        item=dict(question='Asynchronous reset active low, falling edge calibration',
                  header='module TopModule(input clk, input rst_n, output y);')
        text=state.prompt(item,state.signature(item),0)
        self.assertNotIn('p_quiet_n',text)
        self.assertIn('Prism calibration',text)
        self.assertEqual(text.count('End of demonstrations.'),1)
        self.assertEqual(len(set(bank.names(item))),3)
        self.assertNotIn('let hi :=',bank.augment(item,bank.GUIDE))

    def test_overlap_guard(self):
        modified='  '.join(bank.COMB[0].text.upper().split())
        with self.assertRaises(ValueError):
            bank.check_overlap({'q':dict(question=modified)})

    def test_typed_transition(self):
        sig=Interface([('rst',1),('previous',2)],[('x',2)],'clk')
        raw='STATE_BITS 2\nRESET rst 1\n```lean\nlet r := if p_rst = 1#1 then 2#2 else p_state\nr ++ r\n```'
        m=state.parse(sig,raw)
        self.assertEqual(m['reset'],['rst',1])
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(temporal.visible(Path(tmp),sig.inputs[:-1],sig.outputs,m))
            self.assertFalse(temporal.visible(Path(tmp),sig.inputs[:-1],sig.outputs,
                                               dict(m,body='p_state ++ (~~~p_state)')))
        for bad in (raw.replace('2\nRESET','0\nRESET'),raw.replace('rst 1','fake 1'),
                    raw.replace('r ++ r','r'),raw.replace('r ++ r','sorry'),raw+'\n#eval 1'):
            with self.assertRaises(ValueError):
                state.parse(sig,bad)
