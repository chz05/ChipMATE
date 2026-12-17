"""Self-contained tests of the guarded LiveHD route and its trust boundary."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import dual_checks as check
import enhanced_import as extra


class GuardedImport(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def imported(self, header, body, expected=None, exhaustive=True):
        code = header+'\n'+body+'\nendmodule'
        sig = check.interface(dict(header=header))
        result = extra.translate(self.folder, sig, code)
        if result['status'] != 'imported':
            self.fail((self.folder/'diagnostic.txt').read_text())
        self.assertEqual(result['exhaustive'], exhaustive)
        self.assertEqual(result['design'], sha256(code.encode()).hexdigest())
        self.assertEqual((self.folder/'Design.sv').read_text(), code)
        circuit = (self.folder/'Circuit.lean').read_text()
        self.assertEqual(result['circuit'], sha256(circuit.encode()).hexdigest())
        # The actual proof runner strips the body before a second evaluation.
        rows = check.domain(sig)
        self.assertEqual(check.values(sig, circuit.split(':=', 1)[1].strip(), rows),
                         check.simulate(sig, code, rows)[0])
        if expected is not None:
            spec = check.lean._definition('spec', sig.inputs, sig.outputs, expected)
            src = (check.lean._PRE+circuit+spec+check.goal(sig)
                   +'\n  intros\n  unfold circuit spec\n  bv_decide\n#print axioms verified\n')
            ok, log = check.check_lean(src)
            self.assertTrue(ok, log)
        return result

    def test_all_labels_unreachable_default(self):
        self.imported(
            'module TopModule(input [1:0] stamp, input [2:0] ink, output reg [2:0] parcel);',
            """always @(*) case (stamp)
            0: parcel = ink;
            1: parcel = 3'd2;
            2: parcel = 3'd7;
            3: parcel = 3'd4;
            endcase""",
            'if p_stamp = 0#2 then p_ink else if p_stamp = 1#2 then 2#3 '
            'else if p_stamp = 2#2 then 7#3 else 4#3')

    def test_multiple_labels_and_default(self):
        self.imported(
            'module TopModule(input [2:0] kiln, output reg [2:0] gloss);',
            """// Used for a glaze experiment.
            always @* case (kiln)
            1, 3, 4: gloss = 3'd5;
            0, 2: gloss = 3'd1;
            default: gloss = 3'd6;
            endcase""",
            'if (p_kiln == 1#3 || p_kiln == 3#3 || p_kiln == 4#3) then 5#3 '
            'else if (p_kiln == 0#3 || p_kiln == 2#3) then 1#3 else 6#3')

    def test_observable_state(self):
        result = self.imported(
            'module TopModule(input clk, input [1:0] dye, output reg [2:0] vat);',
            """always @(posedge clk) case (dye)
            0: vat <= 1;
            1: vat <= vat+3;
            2: vat <= vat^3;
            default: vat <= vat;
            endcase""",
            'if p_dye = 0#2 then 1#3 else if p_dye = 1#2 then p_previous + 3#3 '
            'else if p_dye = 2#2 then p_previous ^^^ 3#3 else p_previous')
        self.assertEqual(result['route'], 'livehd_guarded_step')

    def test_scaled_offset(self):
        self.imported(
            'module TopModule(input [1:0] tile, input [15:0] mosaic, output [3:0] tint);',
            'assign tint = mosaic[tile * 4 +: 4];',
            "if p_tile = 0#2 then BitVec.extractLsb' 0 4 p_mosaic "
            "else if p_tile = 1#2 then BitVec.extractLsb' 4 4 p_mosaic "
            "else if p_tile = 2#2 then BitVec.extractLsb' 8 4 p_mosaic "
            "else BitVec.extractLsb' 12 4 p_mosaic", exhaustive=False)

    def test_signed_order_and_widening(self):
        self.imported(
            'module TopModule(input [2:0] mist, input [3:0] dew, output cold, output [4:0] total);',
            '''wire signed [2:0] a = mist;
            wire signed [3:0] b = dew;
            assign cold = a < b;
            assign total = a + b;''',
            '(if BitVec.slt (BitVec.signExtend 4 p_mist) p_dew then 1#1 else 0#1) ++ '
            '((BitVec.signExtend 5 p_mist) + (BitVec.signExtend 5 p_dew))')

    def test_wide_selector(self):
        self.imported(
            'module TopModule(input [9:0] pen, input [1023:0] atlas, output bit_out);',
            'assign bit_out = atlas[pen];', exhaustive=False)

    def test_ordinary_comments_preserve_original(self):
        header = 'module Seal(input [2:0] ink, output dry);'
        body = ' /* pigment */ assign dry = ink[1]; // end of data\nendmodule'
        canonical = extra.verification_copy(dict(header=header), header + body)
        self.assertEqual(canonical.split()[1], 'TopModule(input')
        self.assertNotIn('/*', canonical)

    def test_unsafe_sources_rejected(self):
        header = 'module TopModule(input [1:0] pigment, output reg dry);'
        for i, body in enumerate((
                'always @* if (pigment[0]) dry = 1;',
                "always @* dry = 1'bx;",
                "always @* dry = 1'bz;",
                'always @* dry = pigment[pigment];',
                'always @* dry = pigment[0]; always @* dry = pigment[1];',
                'initial dry = 1; always @* dry = pigment[0];',
                'always @* casex(pigment) 0: dry=1; default: dry=0; endcase',
                '/* synthesis translate_off */ always @* dry = pigment[1];',
                'always @(pigment[0]) dry = pigment[1];',
                'always @(negedge pigment[0]) dry <= pigment[1];',
                'always @* dry = 1; /*',
                'always @* dry = pigment[0];\nendmodule\nmodule Other();',
                'always @* dry = pigment[0];\n`include "Other.sv"',
        )):
            with self.subTest(body=body):
                sig = check.interface(dict(header=header))
                r = extra.translate(self.folder/str(i), sig, header + body + '\nendmodule')
                self.assertEqual(r['status'], 'untranslated')

    def test_unrepresentable_hidden_state(self):
        header = 'module TopModule(input clk, input bake, output reg dry);'
        code = header+'reg seal; always @(posedge clk) begin seal<=bake; dry<=seal; end endmodule'
        self.assertEqual(extra.translate(self.folder, check.interface(dict(header=header)), code)['status'],
                         'untranslated')

    def test_replay_disagreement_blocks_translation(self):
        header = 'module TopModule(input dye, output tint);'
        sig = check.interface(dict(header=header))
        with patch.object(extra, '_model', return_value="def circuit (p_dye : BitVec 1) : BitVec 1 := 0#1"):
            result = extra.translate(self.folder, sig, header+'assign tint=dye; endmodule')
        self.assertEqual(result['status'], 'untranslated')
        self.assertFalse((self.folder/'Circuit.lean').exists())

    def test_nonexclusive_and_incomplete_parallel_selects(self):
        eq = lambda y,v: dict(type='$eq', connections=dict(A=[10,11], B=[v,'0'], Y=[y]))
        pins = dict(A=['x'], B=['1','0'], S=[12,13], Y=[14])
        with self.assertRaises(check.Invalid):
            extra._parallel(pins, {12:eq(12,'1'),13:eq(13,'0')})
        with self.assertRaises(check.Invalid):
            extra._parallel(dict(pins, A=['0']), {12:eq(12,'1'),13:eq(13,'1')})


if __name__ == '__main__':
    unittest.main()
