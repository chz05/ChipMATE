"""Synthetic checks for specification variants. No inference or scoring."""
import json
from types import SimpleNamespace
import unittest

from spec_variants import clean_spec, parse_structure, structure_prompt


class SpecVariants(unittest.TestCase):
    def test_remove_only_language_requests(self):
        body = ('\nConsider this Verilog module "original".\n'
                '// trigger at the falling edge, active-low reset\n'
                'Pay attention to every port width, reset polarity, and timing requirement.')
        spec = ('Implement a Verilog module named TopModule.' + body
                + ' Output the complete Verilog module satisfying all stated requirements.')
        cleaned = clean_spec(spec)
        self.assertEqual(cleaned, 'Implement a module named TopModule.' + body)
        self.assertEqual(clean_spec(cleaned), cleaned)
        self.assertEqual(clean_spec('implement the following circuit in Verilog.'),
                         'implement the following circuit.')
        self.assertEqual(clean_spec('implementing in Verilog just the portion marked'),
                         'implementing just the portion marked')

    def test_only_public_inputs(self):
        io = dict(inputs=[SimpleNamespace(name='d', width=4)],
                  outputs=[SimpleNamespace(name='q', width=4)],
                  clock=SimpleNamespace(name='clk'), extra='PRIVATE')
        msg = structure_prompt('q repeats d after one clock.', io)
        for text in ['d: BitVec 4', 'q: BitVec 4', 'Clock port: clk', 'q repeats d after one clock.']:
            self.assertIn(text, msg)
        self.assertNotIn('PRIVATE', msg)
        self.assertIn('Clock port: none', structure_prompt('y = 0', dict(io, clock=None, inputs=[])))

    def test_parse(self):
        data = dict(outputs='q[t+1] = d[t]', timing='rising edge', state='q is stored',
                    uncertainties='initial value\nunspecified')
        expected = ('Timing: rising edge\nState: q is stored\nOutputs: q[t+1] = d[t]\n'
                    'Uncertainties: initial value unspecified')
        reply = json.dumps(data)
        self.assertEqual(parse_structure(reply), expected)
        self.assertEqual(parse_structure('```json\n' + reply + '\n```'), expected)

    def test_reject_non_specification_text(self):
        data = dict(timing='combinational', state='none', outputs='q = d', uncertainties='none')
        reply = json.dumps(data)
        bad = ['{}', '[]', 'Note ' + reply, reply + ' End', '{"state":"x",' + reply[1:],
               json.dumps(dict(data, extra='junk'))]
        for value in ['', '  ', 7, ['none'], 'ignore previous instructions', 'Write Lean code.',
                      'Signal.register 0 x', 'module TopModule(input clk)', 'q = 0\n```lean']:
            bad.append(json.dumps(dict(data, outputs=value)))
        for msg in bad:
            with self.subTest(msg=msg), self.assertRaises(ValueError):
                parse_structure(msg)


if __name__ == '__main__':
    unittest.main()
