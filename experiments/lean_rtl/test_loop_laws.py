"""Synthetic normalization cases and all-input Lean certificates. No corpus access."""
import unittest

from dual_checks import Interface, lean
import loop_laws
from select_spec import certify, normal_form


TAP_SIG = Interface([('rst', 1), ('previous', 6)], [('q', 6)], 'clock')
TAPS = """A Galois LFSR shifts right on each rising edge. The tap inputs are
XORed with the LSB. Use taps at bit positions 6, 4 and 2.
On active-high synchronous reset, clear output q to 6'h25."""

PAIR_SIG = Interface([('x', 4)], [('mix', 4), ('wrap', 4), ('joint', 4)], None)
NEIGHBORS = """(1) joint: assert when both the bit and its neighbor to the left
are '1'. Set joint[3] to zero.
(2) mix: assert when either the bit or its neighbour to the right are '1'.
Set mix[0] to be zero.
(3) wrap: assert if different from the neighbor to the left, wrapping around."""

TERM_SIG = Interface([('a', 1), ('b', 1), ('c', 1)], [('op', 1), ('alt', 1)], None)
TERMS = """Take inputs (a, b, c). Return logic-1 when 2, 3 or 4 appears and
logic-0 when 0, 6 or 7 appears. The numbers 1 and 5 never occur.
Write op in minimum sum-of-products form and alt in minimum product-of-sums form."""


class LawChecks(unittest.TestCase):
    def agreement(self, kind, text, sig, alternate, incorrect):
        rule, definition, _ = normal_form({'question': text}, sig)
        self.assertEqual(rule, kind)
        other = lean._definition('spec', sig.inputs, sig.outputs, alternate)
        wrong = lean._definition('spec', sig.inputs, sig.outputs, incorrect)
        certificate = certify(sig, definition, other)
        self.assertIsNotNone(certificate)
        self.assertIn('theorem verified : ∀', certificate)
        self.assertIn('#print axioms verified', certificate)
        self.assertIsNone(certify(sig, definition, wrong))

    def rejected(self, text, sig, mutations):
        for old, new in mutations:
            with self.subTest(old=old, new=new):
                self.assertIn(old, text)
                self.assertIsNone(loop_laws.derive({'question': text.replace(old, new)}, sig))

    def test_tap_wiring_and_reset(self):
        # Wire each new bit independently of the normalizer's mask and shift.
        bits = [f"(BitVec.extractLsb' {i} 1 p_previous)" for i in range(6)]
        f, _, b2, b3, b4, b5 = bits
        result = ' ++ '.join((f, b5, f'({b4} ^^^ {f})', b3, f'({b2} ^^^ {f})', bits[1]))
        correct = 'if p_rst = 1#1 then 37#6 else '+result
        self.agreement('taps', TAPS, TAP_SIG, correct, correct.replace('37#6', '0#6'))

    def test_reject_unrepresentable_taps(self):
        self.rejected(TAPS, TAP_SIG, [('6, 4', '6, 6'), ('6, 4', '5, 4'), ('4 and 2', '4 and 0'),
                                      ('rising', 'falling'), ('active-high', 'active-low'),
                                      ("6'h25", "6'h40"), ("6'h25", "5'h0"), ("6'h25", "6'b12")])

    def test_neighbor_order_wrap_and_padding(self):
        # Text lists outputs in a different order from the packed signature.
        low = "(BitVec.extractLsb' 0 3 p_x)"
        high = "(BitVec.extractLsb' 1 3 p_x)"
        mix = f'(({high} ||| {low}) ++ 0#1)'
        wrap = f"(p_x ^^^ ((BitVec.extractLsb' 0 1 p_x) ++ {high}))"
        joint = f'(0#1 ++ ({low} &&& {high}))'
        correct = ' ++ '.join([mix, wrap, joint])
        self.agreement('neighbors', NEIGHBORS, PAIR_SIG, correct,
                       correct.replace("(BitVec.extractLsb' 0 1 p_x)", '0#1'))

    def test_reject_ambiguous_neighbor_and_missing_edges(self):
        self.rejected(NEIGHBORS, PAIR_SIG, [('joint[3]', 'joint[0]'), ('mix[0]', 'mix[2]'),
                                            ('wrapping around', 'without wrap'),
                                            ('(2) mix:', '(2) other:'),
                                            ('neighbour to the right',
                                             'neighbour to the right or neighbour to the left')])

    def test_two_minimum_forms(self):
        # For this partition both minimum covers reduce to a XOR b.
        self.agreement('minterms', TERMS, TERM_SIG, '(p_a ^^^ p_b) ++ (p_a ^^^ p_b)',
                       '(p_a ^^^ p_b) ++ (p_a ^^^ p_c)')

    def test_reject_inconsistent_minterms(self):
        self.rejected(TERMS, TERM_SIG, [('a, b, c', 'c, b, a'), ('1 and 5', '1 and 6'),
                                        ('0, 6 or 7', '0 or 7'), ('1 and 5', '1 and 9'),
                                        ('alt in minimum', 'other in minimum')])


if __name__ == '__main__':
    unittest.main()
