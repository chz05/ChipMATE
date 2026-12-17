"""Synthetic examples for the explicit-state LiveHD importer."""
from itertools import product
import unittest

from dual_checks import Invalid
from examples_import import translate
from proof_kernel import evaluate
from select_import import signature


class Sequential(unittest.TestCase):
    def exercise(self, header, body, rows):
        item = {'header':header}
        sig = signature(item)
        model = translate(item, header+'\n'+body+'\nendmodule')
        ins = sig.inputs[:-1] + [('state', model['bits'])]
        outs = [('next', model['bits'])] + sig.outputs
        vectors = [dict(zip((key for key,_ in ins),row,strict=True)) for row in rows]
        values,error = evaluate(ins,outs,model['body'],vectors)
        self.assertIsNone(error)
        return model, values

    def test_post_edge_hidden_state_and_async_load(self):
        h = 'module box(input clk, rst_n, input [3:0] d, output reg [4:0] q, output [1:0] a);'
        body = """
        reg [3:0] t;
        always @(posedge clk or negedge rst_n) begin
          if(!rst_n) begin t<=2; q<=0; end
          else begin
            t<=d[1]?d:t+1;
            q<={t,q[4]};
          end
        end
        assign a=t[2:1]^q[4:3];"""
        rows = list(product((0,1), range(16), [0,1,15,16,20,256,511]))
        model,values = self.exercise(h,body,rows)
        self.assertEqual(model['clock'],'clk')
        self.assertFalse(model['visible'])
        self.assertEqual(model['state'],[['q',5],['t',4]])
        self.assertEqual(model['reset'],['rst_n',0,2])
        for (enable,d,old), y in zip(rows,values,strict=True):
            q = ((old&15)*2 + (old>>8)) if enable else 0
            t = (d if d&2 else (old+1)&15) if enable else 2
            self.assertEqual(y,dict(next=q*16+t,q=q,a=((t>>1)&3)^(q>>3)))

    def test_shared_positive_reset_multiple_visible_outputs(self):
        h = 'module edges(input clk, input reset, input change, output reg [1:0] z, output reg a);'
        body = """
        always @(posedge clk or posedge reset)
          if(reset) begin a<=0; z<=2; end
          else if(change) begin a<=^z; z<={a,z[1]}; end"""
        rows = list(product((0,1),(0,1),range(8)))
        model,values = self.exercise(h,body,rows)
        self.assertTrue(model['visible'])
        self.assertEqual(model['state'],[['z',2],['a',1]])
        self.assertEqual(model['reset'],['reset',1,4])
        for (reset,change,state), y in zip(rows,values,strict=True):
            z,a = divmod(state,2)
            if reset:
                z,a=2,0
            elif change:
                z,a=2*a+(z>>1),z.bit_count()%2
            self.assertEqual(y,dict(next=z*2+a,z=z,a=a))

    def test_sync_reset_and_variable_shift(self):
        h = 'module foo(input sys_clk,rst, input [1:0] n, input [3:0] a, output reg [3:0] z);'
        body = """
        always @(posedge sys_clk)
          if(rst) z<=0;
          else z<=(z << n) ^ (a >> n);"""
        rows = list(product((0,1),range(4),[0,1,7,15],[5,10,15]))
        model,values = self.exercise(h,body,rows)
        self.assertIsNone(model['reset'])
        for (reset,n,a,old),y in zip(rows,values,strict=True):
            z = 0 if reset else ((old<<n)&15)^(a>>n)
            self.assertEqual(y, dict(z=z,next=z))

    def test_case_decode_and_aliased_output(self):
        h = 'module mux(input clk,input [1:0] k,output [1:0] val);'
        body = """
        reg [1:0] data;
        assign val=data;
        always @(posedge clk)
          case(k)
            0: data<=data;
            1: data<=data+1;
            2: data<=data-1;
            default: data<=0;
          endcase"""
        rows=list(product(range(4),range(4)))
        model,values=self.exercise(h,body,rows)
        self.assertTrue(model['visible'])
        self.assertEqual(model['state'],[['data',2]])
        for (k,old),y in zip(rows,values,strict=True):
            val=[old,old+1,old-1,0][k]%4
            self.assertEqual(y,dict(val=val,next=val))

    def test_defaults(self):
        h = ('module pipe #(parameter W = 3) (input clk,input rst,'
             'input [W-1:0] i, output reg [W-1:0] q);')
        body = "always @(posedge clk or posedge rst) if(rst) q<={W{1'b1}}; else q<=i;"
        model,values=self.exercise(h,body,[(0,1,2),(1,2,3)])
        self.assertEqual(model['reset'],['rst',1,7])
        self.assertEqual(values,[dict(q=1,next=1),dict(q=7,next=7)])
        with self.assertRaises(Invalid):
            translate(dict(header=h),h.replace('= 3','= 4')+body+' endmodule')

    def test_reject_unsafe_unsupported_and_changed_abi(self):
        h='module reject(input clk,r,d, output reg q);'
        normal='always @(posedge clk) q<=d;'
        for source in [
            h+'initial q=0; '+normal,
            h.replace('reg q','reg q=0')+normal,
            h+'always @(negedge clk) q<=d;',
            h+'always @(posedge r) q<=d;',
            h+'always @(posedge clk) q<=clk;',
            h+"always @(posedge clk) q<=1'bx;",
            h+'reg t; always @(posedge clk or posedge r) if(r) t<=0; else t<=d; always @(posedge clk) q<=t;',
            h+'reg t; always @(posedge clk or posedge r) if(r) t<=0; else t<=d; always @(posedge clk or negedge r) if(!r) q<=0; else q<=t;',
            h+'always @(posedge clk) q<=#2 d;',
            h+'always @(*) if (d) q = r;',
            h.replace('reg q','reg [1:0] q')+normal,
            h.replace('clk,r,d','clk,s,d')+normal,
            h.replace('clk,r,d','clk,r,signed d')+normal,
            h.replace('reject','other')+normal,
            h+normal+' endmodule module sub(input a);',
        ]:
            with self.subTest(source=source),self.assertRaises(Invalid):
                translate({'header':h},source+' endmodule')


if __name__=='__main__':
    unittest.main()
