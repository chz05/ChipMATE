"""Generated examples with no benchmark dependencies."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import arbitration_laws as laws


def definition(item, body):
    sig = laws.signature(item)
    return laws.check.lean._definition('spec', sig.inputs, sig.outputs, body)


TABLE = dict(header='module M(input x, input a, output y);',
             question='Truth table\na | x | y\n0 | 0 | 1\n1 | 0 | 1\n0 | 1 | 1\n1 | 1 | 0')
MAPPING = dict(header='module M(input [9:0] tag, output fox, output owl);', question="""Assert one flag.
Tag[9:0] | species
10'h332 | owl
10'h024 | fox
Otherwise | none""")
CLOCK = dict(header='module M(input clk, input rst_n, input s, output ready);',
             question='Active-low synchronous reset clears the output to zero. Sample on rising edges.')


class TestProperties(unittest.TestCase):
    def verify(self, item, spec, status):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp)
            ans = laws.assess(dest, item, spec)
            self.assertEqual(ans['status'], status, ans)
            proof = dest/'Properties.lean'
            self.assertEqual(proof.exists(), status in ('proved', 'partial', 'conflict'))
            if proof.exists():
                ok, log = laws.check.check_lean(proof.read_text())
                self.assertTrue(ok, log)
            return ans

    def test_table(self):
        self.assertEqual(laws.derive(TABLE)[0], 'table')
        self.verify(TABLE, definition(TABLE,'~~~ (p_a &&& p_x)'), 'proved')
        self.verify(TABLE, definition(TABLE,'p_a ||| p_x'), 'conflict')
        bad = dict(TABLE, question=TABLE['question']+'\nLast row is unspecified.')
        self.assertIsNone(laws.derive(bad))

    def test_named_flags_preserve_wide_keys_and_output_order(self):
        self.assertEqual(laws.derive(MAPPING)[0], 'mapping')
        body = 'if p_tag = 36#10 then 2#2 else if p_tag = 818#10 then 1#2 else 0#2'
        self.verify(MAPPING, definition(MAPPING,body), 'proved')
        self.verify(MAPPING, definition(MAPPING,body.replace('818#10','50#10')), 'conflict')
        for bad in ('10\'h024 | none','10\'h444 | none','Otherwise | fox owl',
                    'Otherwise | unicorn','Otherwise | fox off','Otherwise | owl\nOtherwise | fox'):
            item = dict(MAPPING, question=MAPPING['question'].replace('Otherwise | none',bad))
            self.assertIsNone(laws.derive(item), bad)

    def test_port_width_default_is_not_a_behavioral_exception(self):
        prefix = 'All input and output ports are one bit unless otherwise\nspecified.\n'
        q = prefix + MAPPING['question']
        self.assertEqual(laws.derive(dict(MAPPING, question=q)), laws.derive(MAPPING))
        self.assertIsNone(laws.derive(dict(MAPPING, question=q+'\nUnless disabled.')))

    def test_numeric_mapping(self):
        item = dict(header='module M(input [2:0] zone, output [1:0] code);',
                    question="zone | code\n3'd7 | 2'h3\n3'b010 | 2'd1\ndefault | 0")
        self.verify(item,definition(item,'if p_zone = 7#3 then 3#2 else '
                                    'if p_zone = 2#3 then 1#2 else 0#2'), 'proved')
        self.assertIsNone(laws.derive(dict(item, question=item['question'].replace("3'd7","3'd9"))))

    def test_reset_is_necessary_only(self):
        self.assertIsNone(laws.derive(CLOCK))
        self.verify(CLOCK, definition(CLOCK,'p_rst_n &&& p_s'), 'partial')
        self.verify(CLOCK, definition(CLOCK,'p_s'), 'conflict')
        state = dict(bits=1,visible=False,reset=['rst_n',0],body='p_state ++ (p_rst_n &&& p_s)')
        self.verify(CLOCK,state,'partial')
        self.verify(CLOCK,dict(state,body='0#1 ++ p_state'),'conflict')
        unknown = dict(CLOCK,question='Enable writes on positive edges.')
        self.verify(unknown,state,'absent')

    def test_onehot_domain_is_not_full(self):
        item = dict(header='module M(input [1:0] mode, input advance, output [1:0] next_state);',
                    question="""Moore machine with one-hot state encoding: Idle=2'b01, Run=2'b10.
State | Next state advance=1, Next state advance=0 | Output
Idle | Run, Idle | 0
Run | Run, Idle | 1""")
        self.assertIsNone(laws.derive(item))
        self.verify(item, definition(item,'if p_advance = 1#1 then 2#2 else 1#2'), 'partial')
        self.verify(item, definition(item,'p_mode'), 'conflict')

    def test_inconclusive(self):
        spec = definition(TABLE,'p_a')
        with patch.object(laws.check,'check_lean',return_value=(False,'timeout')):
            self.verify(TABLE,spec,'unknown')
        self.verify(TABLE,spec+'#eval 0\n','unknown')


if __name__ == '__main__':
    unittest.main()
