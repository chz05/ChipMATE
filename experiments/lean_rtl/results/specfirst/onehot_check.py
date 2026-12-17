"""Post-evaluation check of two fixed private submissions using the public state diagram."""
from hashlib import sha256
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[2] / 'runs/specfirst/repairs/vev2/Prob099_m2014_q6c'
HASHES = {
    'original': '12948fd5f9064e4dcfc02d4fcf59c912f24916d9db16610afec1b8bd86b15cb6',
    'new_0': '4eb33dc36087c227ca9d2b2428d836ddb3b84fb37b5d0ee38c279501b19a25c5',
}
# Rows A through F, next-state indices for w=0 and w=1. Only legal one-hot inputs.
TRANSITIONS = [(1, 0), (2, 3), (4, 3), (5, 0), (4, 3), (2, 3)]
PROBE = """module smoke;
reg [5:0] y;
reg w;
wire Y1, Y3;
TopModule dut(.y(y), .w(w), .Y1(Y1), .Y3(Y3));
integer i, j;
initial begin
  for (i = 0; i < 6; i = i + 1)
    for (j = 0; j < 2; j = j + 1) begin
      y = 6'b1 << i;
      w = j;
      #1;
      $display("%b%b", Y1, Y3);
    end
end
endmodule
"""


def check():
    expected = [f"{int(n == 1)}{int(n == 3)}" for row in TRANSITIONS for n in row]
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / 'probe.sv').write_text(PROBE)
        for branch, digest in HASHES.items():
            source = (ROOT / branch / 'Native.sv').read_bytes()
            if sha256(source).hexdigest() != digest:
                raise ValueError('Changed submission')
            (folder / 'design.sv').write_bytes(source)
            subprocess.run(['iverilog', '-g2012', '-Wall', '-o', 'smoke', '-s', 'smoke',
                            'design.sv', 'probe.sv'], check=True, cwd=folder, timeout=15)
            got = subprocess.check_output(['vvp', 'smoke'], text=True, cwd=folder, timeout=15)
            matches = sum(a == b for a, b in zip(got.splitlines(), expected, strict=True))
            print(branch, matches, 'of', len(expected), 'legal transitions')


if __name__ == '__main__':
    check()
