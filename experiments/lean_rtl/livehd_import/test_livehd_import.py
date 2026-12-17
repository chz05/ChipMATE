"""Compare small hand-written RTL examples with the LiveHD-backed translation."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

if __package__:
    from .livehd_import import convert, frontend
else:
    from livehd_import import convert, frontend


# ANSI module ports, combinational body, input and output order.
CASES = [
    ('input a,b, output x', 'assign x=a^b;', 'a b', 'x'),
    ('input [2:0] a,b, input s, output [2:0] out', 'assign out=s?b:a;', 'a b s', 'out'),
    ('input [1:0] A,B, output eq,ne,lt,gt,le,ge',
     'assign eq=A==B; assign ne=A!=B; assign lt=A<B; assign gt=A>B; assign le=A<=B; assign ge=A>=B;',
     'A B', 'eq ne lt gt le ge'),
    ('input [2:0] in, output [1:0] out', 'assign out=in[0]+in[1]+in[2];', 'in', 'out'),
    ('input [3:0] x,y, output [3:0] sum, output carry', 'assign {carry,sum}=x+y;', 'x y', 'sum carry'),
    ('input a,b, output o1, output reg o2', 'assign o1=a&b; always @(*) o2=a&b;', 'a b', 'o1 o2'),
    ('input [3:0] x, output y,z,h,j', 'assign y=^x; assign z=&x; assign h=|x; assign j=~^x;', 'x', 'y z h j'),
    ('input [1:0] a,b, output y,z,v', 'assign y=a&&b; assign z=a||b; assign v=!a;', 'a b', 'y z v'),
    ('input [7:0] in, output [7:0] x',
     'assign x={in[0],in[1],in[2],in[3],in[4],in[5],in[6],in[7]};', 'in', 'x'),
    ('output [1:0] c', "assign c=2'b10;", '', 'c'),
    ('input [2:0] a,b, output [3:0] x, output [5:0] p, output [7:0] q',
     'assign x=a-b; assign p=a*b; assign q=a<<b;', 'a b', 'x p q'),
    ('input [3:0] a,b, output reg x', 'always @* begin if(a==b) x=1; else x=0; end', 'a b', 'x'),
]


@unittest.skipUnless(os.getenv('LIVEHD_EMITTER'), 'build the LiveHD helper first')
class TestLiveHD(unittest.TestCase):
    def test_exhaustive_binary_domain(self):
        total = 0
        for ports, body, ins, outs in CASES:
            with self.subTest(body=body), tempfile.TemporaryDirectory() as tmp:
                source = f'module TopModule({ports}); {body} endmodule'
                inputs, outputs = ins.split(), outs.split()
                module = frontend(source)
                expr = convert(module)
                widths = {n: len(d['bits']) for n, d in module['ports'].items()}
                self.assertEqual(list(widths), inputs + outputs)
                count = 1 << sum(widths[n] for n in inputs)
                test = 'module test; integer i; '
                for name in inputs + outputs:
                    kind = 'reg' if name in inputs else 'wire'
                    test += f'{kind} [{widths[name]-1}:0] {name}; '
                test += f'TopModule top(.*); initial begin for (i=0; i<{count}; i=i+1) begin '
                if inputs:
                    test += '{' + ','.join(inputs) + '}=i; '
                test += '#1; $display("%d", {' + ','.join(outputs) + '}); end end endmodule'
                (Path(tmp)/'test.sv').write_text(source + '\n' + test)
                subprocess.run(['iverilog', '-g2012', '-o', 'sim', 'test.sv'], cwd=tmp, check=True, timeout=15)
                result = subprocess.run(['vvp', 'sim'], cwd=tmp, capture_output=True,
                                        text=True, check=True, timeout=15)
                values = result.stdout.splitlines()
                self.assertEqual(len(values), count)
                for packed, value in enumerate(values):
                    args = []
                    for name in reversed(inputs):
                        w = widths[name]
                        args.insert(0, f'{packed % (1 << w)}#{w}')
                        packed >>= w
                    expr += f"example : circuit {' '.join(args)} = {int(value)} := by decide\n"
                (Path(tmp)/'Check.lean').write_text(expr)
                subprocess.run([os.getenv('LEAN_BIN', 'lean'), 'Check.lean'], cwd=tmp, check=True, timeout=45)
                total += count
        self.assertEqual(total, 1025)

    def test_rejected(self):
        for body in ['always @(posedge a) x<=a;', 'always @* if(a) x=1;',
                     "assign x=1'bx;", "assign x=1'bz;", 'initial x=1;', 'assign x=missing;']:
            with self.subTest(body=body), self.assertRaises(ValueError):
                convert(frontend(f'module TopModule(input a, output reg x); {body} endmodule'))


if __name__ == '__main__':
    unittest.main()
