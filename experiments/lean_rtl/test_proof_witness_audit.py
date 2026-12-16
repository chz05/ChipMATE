import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import proof_witness_audit as audit
import proof_boundary as toy


class TestWitnessAudit(unittest.TestCase):
    def test_repeat_and_attribution(self):
        sig = toy.pilot.sim.stimuli(toy.ITEM['header'],42,2)
        ex = dict(inputs={'x':65535}, contract={'y':65535}, reference={'y':0}, rtl={'y':0})
        correct = toy.ITEM['header']+" assign y = &x ? x : x + 16'd1; endmodule"
        final = dict(control=toy.BAD_DUT.encode(),proof=correct.encode())
        events = [(ex,toy.BAD_REF,toy.BAD_DUT)]*2
        counts = audit.diagnose((sig,toy.SPEC,events),final,correct)
        self.assertEqual(counts['distinct_inputs'],1)
        self.assertEqual(counts['control_wrong_proof_right'],1)
        self.assertEqual(counts['events_contract_right'],2)
        self.assertEqual(counts['candidate_events'],2)
        self.assertEqual(counts['rtl_at_discovery_different'],2)
        reverse = audit.diagnose((sig,toy.SPEC,events),final,toy.BAD_DUT)
        self.assertEqual(reverse['events_reference_right'],2)
        self.assertEqual(reverse['control_right_proof_wrong'],1)

    def test_requires_recorded_grades(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(audit,'oracle') as oracle:
            with self.assertRaises(FileNotFoundError):
                audit.audit(Path(tmp),1)
            oracle.assert_not_called()


if __name__=='__main__':
    unittest.main()
