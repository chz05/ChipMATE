"""Use only synthetic RTL and simulator inputs inside temporary directories."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import dual_score as ds

REF = b'module RefModule(output wire q); assign q = 1; endmodule\n'
GOOD = b'module TopModule(output wire q); assign q = 1; endmodule\n'
BAD = GOOD.replace(b'q = 1', b'q = 0')
TB = b'''module tb;
wire ref_value, actual;
RefModule ref_inst(ref_value);
TopModule dut(actual);
wire tb_mismatch = (actual !== ref_value);
initial begin
  $dumpfile("trace.vcd");
  $dumpvars(0, tb_mismatch, actual);
  #1;
  $display("SYNTHETIC PRIVATE TRACE");
  $display("Mismatches: %0d in 1 samples", actual !== ref_value);
  $finish;
end
endmodule
'''


class Tests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.out = Path(directory.name).resolve()
        self.dataset = self.out/'fake'
        self.dataset.mkdir()
        self.tasks = {f'Prob{i:03d}_synthetic': dict(status='unsupported', first=None, verified=None)
                      for i in range(1, 157)}
        self.key = next(iter(self.tasks))

    def write(self, key, first, verified):
        folder = self.out/'submissions'/key
        folder.mkdir(parents=True, exist_ok=True)
        if verified:
            self.tasks[key]['status'] = 'proved'
        for arm, data in zip(ds.ARMS, (first, verified), strict=True):
            if data:
                (folder/(arm+'.sv')).write_bytes(data)
                self.tasks[key][arm] = ds.digest(data)

    def freeze(self):
        (self.out/'frozen.json').write_text(json.dumps(dict(tasks=self.tasks)))

    def fixture(self):
        self.write(self.key, GOOD, GOOD)
        self.write('Prob002_synthetic', BAD, GOOD)
        self.freeze()
        for k in self.tasks:
            ref, tb = ds.sources(self.dataset, k)
            ref.write_bytes(REF)
            tb.write_bytes(TB)

    def test_blind_integration(self):
        self.fixture()
        original = Path.open

        def guard(path, *args, **kwargs):
            if path.name.endswith(('_ref.sv', '_test.sv')):
                self.fail('Python opened a simulator input')
            return original(path, *args, **kwargs)

        with patch.object(Path, 'open', guard):
            result = ds.score(self.out, self.dataset)
            self.assertEqual(result, ds.score(self.out, self.dataset))
        self.assertEqual(result['simulations'], 3)
        self.assertEqual(result['tasks'][self.key], dict(first='pass', verified='pass'))
        self.assertEqual(result['tasks']['Prob002_synthetic'], dict(first='mismatch', verified='pass'))
        self.assertEqual(result['summary']['verified']['pass_rate'], 2/156)
        self.assertEqual(result['summary']['verified']['outcomes']['no_submission'], 154)
        self.assertEqual(result['waveform_compatibility'], [])
        self.assertNotIn('PRIVATE TRACE', (self.out/'scores.json').read_text())

    def test_waveform_probe_only(self):
        ref, tb = ds.sources(self.dataset, self.key)
        ref.write_bytes(REF)
        src = TB.replace(b'wire tb_mismatch = (actual !== ref_value);', b'')
        tb.write_bytes(src)
        self.assertEqual(ds.simulate(self.dataset, self.key, GOOD), ('pass', True))
        self.assertEqual(ds.simulate(self.dataset, self.key, BAD), ('mismatch', True))
        self.assertEqual(tb.read_bytes(), src)

    def test_fails_before_opening_dataset(self):
        self.write(self.key, GOOD, GOOD)
        self.tasks[self.key]['status'] = 'ambiguous'
        self.freeze()
        with self.assertRaisesRegex(ValueError, 'Proof status'):
            ds.score(self.out, self.dataset)
        self.tasks[self.key]['status'] = 'proved'
        self.tasks[self.key]['first'] = ds.digest(BAD)
        self.freeze()
        with self.assertRaisesRegex(ValueError, 'Changed RTL'):
            ds.score(self.out, self.dataset)
        self.tasks.pop(self.key)
        self.freeze()
        with self.assertRaisesRegex(ValueError, '156'):
            ds.score(self.out, self.dataset)
        self.assertFalse((self.out/'scoring.json').exists())

    def test_changed_freeze_during_scoring(self):
        self.fixture()

        def change(*args):
            self.assertTrue((self.out/'scoring.json').is_file())
            self.tasks[self.key]['tampered'] = True
            self.freeze()
            return 'pass', False

        with patch.object(ds, 'simulate', change), self.assertRaisesRegex(ValueError, 'changed'):
            ds.score(self.out, self.dataset, workers=1)
        self.assertFalse((self.out/'scores.json').exists())


if __name__ == '__main__':
    unittest.main()
