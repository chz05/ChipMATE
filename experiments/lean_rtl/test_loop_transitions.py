"""Synthetic state diagrams and real Lean evaluations of packed definitions."""
import unittest

import dual_checks as check
import loop_transitions as transitions


TABLE = """Moore machine with one-hot state encoding: C=3'b010, A=3'b100, B=3'b001.
State | Next state sel=1, Next state sel=0 | Output
A | C, A | 0
C | C, B | 1
B | B, A | 1"""
TABLE_SIG = check.Interface([('sel',1),('state',3)],[('flag',1),('next_state',3)],None)

SUBSET = """Assume one-hot code with state assignment present[2:0] = 010(Q), 100(R), 001(P)
P (1) --1--> R
P (1) --0--> Q
Q (1) --0--> P
Q (1) --1--> Q
R (0) --0--> Q
R (0) --1--> P
The output signal load should be the input of state flip-flop present[2].
The output signal move should be the input of state flip-flop present[1].
"""
SUB_SIG = check.Interface([('present',3),('go',1)],[('move',1),('load',1)],None)

INDEXED = """The one-hot encoding is explicit. vec[0] through vec[2] correspond to the states M4 through M6.
The outputs are given as "(hi, lo)".
M6 (1, 0) --1--> M6
M6 (1, 0) --0--> M6
M4 (0, 1) --1--> M5
M4 (0, 1) --0--> M6
M5 (0, 0) --1--> M4
M5 (0, 0) --0--> M4
The next_state[0] through next_state[2] correspond to the transition to next states M4 through M6.
"""
IDX_SIG = check.Interface([('vec',3),('x',1)],[('lo',1),('next_state',3),('hi',1)],None)

ARROWS = """Assume outputs are 0 unless specified.
S () --k=0--> S
S () --k=1--> T
T (ticking=1) --(always go to next cycle)--> U
U (ticking=1) --(always go to next cycle)--> V
V (finished=1) --r=0--> V
V (finished=1) --r=1--> S
Use one-hot encoding is used: (S, T, U, V) = (4'b0001, 4'b0010, ... , 4'b1000)
- advance -- Assert when next-state is U state
- restart -- Assert when next-state is S state
"""
ARR_SIG = check.Interface([('s',4),('k',1),('r',1)],
                          [('finished',1),('advance',1),('restart',1),('ticking',1)],None)


def derive(text,sig):
    return transitions.derive(dict(question=text),sig)


class Tests(unittest.TestCase):
    def check_function(self,text,sig,fn):
        body, guidance = derive(text,sig)
        self.assertTrue(all(s.startswith('(') and s.endswith(')') for s in body.split(' ++ ')))
        self.assertIn('OR',guidance)
        check.lean._definition('spec',sig.inputs,sig.outputs,body)
        rows = check.domain(sig)
        ys = check.values(sig,body,rows)
        self.assertEqual(ys,[fn(**row) for row in rows])

    def test_table(self):
        # Compute an independent image of the active subset by walking the table.
        def expected(sel,state):
            dst = (1,2,2) if sel else (4,1,4)
            active = 0
            for i,bit in enumerate(dst):
                if state >> i & 1:
                    active |= bit
            return dict(flag=int(bool(state & 3)),next_state=active)
        self.check_function(TABLE,TABLE_SIG,expected)

    def test_partial_outputs_named_explicitly(self):
        def expected(present,go):
            return dict(load=go & present, move=int(bool(present & (2 if go else 5))))
        self.check_function(SUBSET,SUB_SIG,expected)

    def test_indexed_multi_active_and_out_of_order_outputs(self):
        def expected(vec,x):
            return dict(lo=vec & 1,hi=vec >> 2,
                        next_state=(vec&4) | ((vec&2)>>1) | ((2 if x else 4) if vec&1 else 0))
        self.check_function(INDEXED,IDX_SIG,expected)

    def test_named_outputs_and_unconditional_edges(self):
        def expected(s,k,r):
            return dict(finished=s>>3,advance=(s>>1)&1,ticking=int(bool(s&6)),
                        restart=int(bool((s&1 and not k) or (s&8 and r))))
        self.check_function(ARROWS,ARR_SIG,expected)

    def test_abstain(self):
        for text,sig in (
            (TABLE.replace('one-hot','binary'),TABLE_SIG),
            (TABLE.replace('001','010'),TABLE_SIG),
            (TABLE.replace('001','011'),TABLE_SIG),
            (TABLE.replace('sel=0','sel=1'),TABLE_SIG),
            (TABLE.replace('sel=0','bad=0'),TABLE_SIG),
            (TABLE.replace('B | B, A | 1',''),TABLE_SIG),
            (TABLE.replace('C, A','Z, A'),TABLE_SIG),
            (SUBSET.replace('move should','missing should'),SUB_SIG),
            (SUBSET.replace('present[2].','present[5].'),SUB_SIG),
            (SUBSET.replace('P (1) --1','P (0) --1'),SUB_SIG),
            (SUBSET.replace('P (1) --1','P (1) --0'),SUB_SIG),
            (INDEXED.replace('M4 through M6','M5 through M6'),IDX_SIG),
            (INDEXED.replace('hi, lo','hi, bad'),IDX_SIG),
            (ARROWS.replace('k=0','r=0'),ARR_SIG),
            (ARROWS.replace('U, V','T, V'),ARR_SIG),
            (ARROWS.replace('0010','0100'),ARR_SIG),
            (ARROWS.replace('1000','0100'),ARR_SIG),
            (ARROWS.replace('outputs are 0','outputs are unknown'),ARR_SIG),
            (ARROWS.replace('advance --','missing --'),ARR_SIG),
            (ARROWS.replace('r=0','bad=0'),ARR_SIG),
            (ARROWS+'\nU () --k=1--> V',ARR_SIG),
            (ARROWS,check.Interface(ARR_SIG.inputs,ARR_SIG.outputs,'clk')),
        ):
            with self.subTest(text=text):
                self.assertIsNone(derive(text,sig))


if __name__=='__main__':
    unittest.main()
