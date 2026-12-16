"""No model or benchmark access. Exercise the original evaluator on a synthetic circuit."""
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import chipmate_v_lean as experiment
from chipmate_v_lean import pair
from test_paired_agents import HEADER, VERILOG, LEAN


class RecordedStub:
    def __init__(self, key, answer):
        self.key = key
        self.answer = answer

    def submit(self, path, prompt, seed):
        payload = dict(model=pair.MODELS[self.key][0],messages=[dict(role='user',content=prompt)],
                       seed=seed,**pair.PARAMS)
        if self.key=='L':
            payload['chat_template_kwargs'] = {'enable_thinking':False}
        pair.seal(path,dict(payload=payload,content=self.answer,finish='stop',tokens=42))
        reply = Future()
        reply.set_result(self.answer)
        return reply


class TestChipmateLean(unittest.TestCase):
    def test_generation_and_audit(self):
        key = 'demo/accumulator'
        data = {key:dict(question='Sum.',header=HEADER)}
        for broken in (False,True):
            with self.subTest(broken=broken), tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp)
                agents = dict(verilog=RecordedStub('V','```verilog\n'+VERILOG+'\n```'),
                              lean=RecordedStub('L','' if broken else '```lean\n'+LEAN+'\n```'))
                with patch.object(experiment,'SIZES',{'demo':1}):
                    cfg = experiment.config(data)
                self.assertEqual(cfg['roles'],dict(verilog='V',lean='L'))
                self.assertEqual(set(cfg['checkpoints']),{'V','L'})
                with ThreadPoolExecutor(3) as sim, ThreadPoolExecutor(3) as checks:
                    result = experiment.trajectory(out,key,data[key],agents,sim,checks)
                self.assertEqual(result['lean']['selected'],[2,2] if broken else [0,0])
                self.assertEqual(len(result['lean']['history']),3 if broken else 1)
                self.assertFalse((out/'python').exists())
                for arm in experiment.ARMS:
                    root = out/arm
                    pair.seal(root/'manifest.json',dict(cfg,arm=arm))
                    pair.seal(root/'frozen.json',dict(manifest_sha256=pair.sha(root/'manifest.json'),
                              tasks={key:result[arm]}))
                experiment.verify(out,data,cfg)
                path = out/'first'/key/'v0.json'
                row = pair.read(path)
                row['payload']['model'] = 'Qwen3.5-9B'
                pair.pr.batch.write_json(path,row)
                with self.assertRaisesRegex(ValueError,'Invalid prompt'):
                    experiment.verify(out,data,cfg)


if __name__=='__main__':
    unittest.main()
