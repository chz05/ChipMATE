"""Synthetic only. Run with python3 -B isolated_test.py after sourcing env.sh."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import isolated


class IsolationTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.work = Path(d.name) / 'job'
        self.work.mkdir(mode=0o700)
        self.secret = self.work.parent / 'outside'
        self.secret.write_text('private')

    def invoke(self, command, data=None, timeout=10):
        result = isolated.run(command, cwd=self.work, input=data, timeout=timeout)
        self.assertEqual(result.returncode, 0, (result.stdout[:500], result.stderr[:500]))
        return result.stdout

    def test_python_io(self):
        (self.work / 'Ref.py').write_text("""
import json, os, sys, tempfile
assert sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode
assert 'TEST_SECRET' not in os.environ
assert all(os.environ[k] == os.getcwd() for k in ('HOME', 'TMPDIR', 'TEMP', 'TMP'))
assert tempfile.gettempdir() == os.getcwd()
with open('answer', 'w') as f:
    f.write(str(sum(json.loads(input()))))
print(open('answer').read())
""")
        with patch.dict(os.environ, TEST_SECRET='never pass this'):
            self.assertEqual(self.invoke(['python3', '-I', '-B', 'Ref.py'], b'[2,3]\n'), b'5\n')

    def test_denied(self):
        (self.work / 'link').symlink_to(self.secret)
        source = """
import os, socket, resource
def denied(call):
    try:
        call()
    except PermissionError:
        return
    raise AssertionError(call)
for path in ('../outside', 'link', '/proc/self/environ', '/etc/passwd'):
    denied(lambda: open(path, 'rb'))
denied(lambda: os.listdir('..'))
denied(lambda: open('../outside', 'w'))
denied(lambda: os.truncate('../outside', 0))
denied(lambda: os.chmod('../outside', 0o600))
denied(lambda: os.unlink('../outside'))
denied(lambda: os.kill(os.getppid(), 0))
denied(lambda: os.fork())
denied(lambda: socket.socket())
denied(lambda: socket.socket(socket.AF_UNIX))
denied(lambda: os.execv('/bin/true', ['/bin/true']))
for resource_id in (resource.RLIMIT_AS, resource.RLIMIT_FSIZE, resource.RLIMIT_CPU,
                    resource.RLIMIT_NPROC, resource.RLIMIT_NOFILE):
    assert resource.getrlimit(resource_id)[1] > 0
"""
        self.invoke(['python3', '-c', source])
        self.assertEqual(self.secret.read_text(), 'private')

    def test_timeout(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            isolated.run(['python3', '-c', 'import time; time.sleep(10)'],
                         cwd=self.work, timeout=0.1)

    def test_output_bound(self):
        p = isolated.run(['python3', '-c', 'import sys; sys.stdout.write("X" * 9000000)'],
                         cwd=self.work, timeout=5)
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(len(p.stdout), 8 << 20)

    def test_invalid_setup(self):
        with self.assertRaises(ValueError):
            isolated.run(['/bin/sh', '-c', 'true'], cwd=self.work, timeout=1)
        self.work.chmod(0o755)
        with self.assertRaises(ValueError):
            isolated.run(['python3', '-c', 'pass'], cwd=self.work, timeout=1)

    def test_icarus(self):
        (self.work / 'Test.sv').write_text("""
module top;
    integer fd;
    reg [7:0] a;
    initial begin
        fd = $fopen("../outside", "r");
        if (fd != 0) $fatal(1, "outside");
        a = 3;
        #1;
        $display("%0d", a + 2);
        $finish;
    end
endmodule
""")
        self.invoke(['iverilog', '-g2012', '-s', 'top', '-o', 'dut.vvp', 'Test.sv'])
        self.assertEqual(self.invoke(['vvp', '-n', 'dut.vvp']).strip(), b'5')

    def test_lean(self):
        sparkle = Path(os.environ['LEANRTL_ROOT']) / 'sparkle'
        lean = subprocess.check_output(['elan', 'which', 'lean'], cwd=sparkle, text=True).strip()
        (self.work / 'Ref.lean').write_text("""
import Std
def main : IO Unit := do
  let contents ← try IO.FS.readFile "../outside" catch _ => pure "denied"
  let line ← (← IO.getStdin).getLine
  let x := BitVec.ofNat 8 line.trimAscii.toString.toNat!
  IO.println s!"{contents} {(x + 2).toNat}"
""")
        self.assertEqual(self.invoke([lean, '--run', 'Ref.lean'], b'3\n'), b'denied 5\n')


if __name__ == '__main__':
    unittest.main()
