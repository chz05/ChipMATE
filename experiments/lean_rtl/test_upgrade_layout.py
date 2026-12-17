"""A multiline binding must retain its Lean block layout through finite replay."""
from pathlib import Path
import tempfile
import unittest

import dual_checks as check
import upgrade_layout as layout


class LayoutTest(unittest.TestCase):
    def test_equivalent_and_wrong(self):
        sig=check.Interface([('ore',3)],[('ash',3)],None)
        definition=lambda n,v: check.lean._definition(n,sig.inputs,sig.outputs,v)
        code="module TopModule(input [2:0] ore, output [2:0] ash);assign ash=ore ^ 3'd3;endmodule"
        circuit=definition('circuit','p_ore ^^^ 3#3')
        for i,status in [(3,'proved'),(2,'counterexample')]:
            spec=definition('spec',f'let folded := p_ore ^^^ {i}#3\nfolded')
            with self.subTest(status=status), tempfile.TemporaryDirectory() as t:
                self.assertEqual(layout.recheck(Path(t),sig,code,circuit,spec)['status'],status)
                self.assertEqual((Path(t)/'Spec.lean').read_text(),spec)
