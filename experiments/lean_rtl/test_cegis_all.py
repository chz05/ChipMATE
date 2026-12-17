"""No real tasks, services or grading data. Check the high-budget variant."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cegis_all_run as run
import test_upgrade as synthetic


class Policy(unittest.TestCase):
    def test_acceptance(self):
        for pair,expected in [(['proved','proved'],'accepted'),(['proved'],'missing_second'),
                              (['bounded','bounded'],'inconclusive'),(['invalid'],'inconclusive'),
                              (['proved','counterexample'],'repair')]:
            self.assertEqual(run.action(pair,3,['a','b'],0.9,0.95,True),expected)
        for before,after,ok,why in [(1.,0.98,True,'python_regression'),
                                    (0.5,0.6,False,'regression'),(None,None,True,'python_regression')]:
            self.assertEqual(run.action(['proved']*2,5,['a','b'],before,after,ok),why)
        self.assertEqual(run.action(['proved']*2,10,['a','b'],0.,1.,True),'accepted')
        self.assertEqual(run.action(['counterexample'],10,['a'],0.,1.,True),'budget')

    def test_ten_actual_requests_and_frozen_fallback(self):
        code=synthetic.CODE
        spec=synthetic.definition()
        error=dict(status='counterexample',witness={'inputs':{'stamp':0,'ink':1},
                    'rtl':{'parcel':2},'spec':{'parcel':1}})
        partner=SimpleNamespace(original=0.99,observe=lambda w:w['rtl'],agreement=lambda c:1.)
        calls=[]
        def ask(path,prompt,seed,limit):
            calls.append((seed,limit))
            self.assertEqual(prompt.count('"revision"'),len(calls))
            return '```verilog\n'+code+'\n```'
        with TemporaryDirectory() as tmp, patch.object(run,'READINGS',Path(tmp)), \
               patch.object(run.partners,'partner',return_value=partner), \
               patch.object(run.base,'pool_codes',return_value=[code]), \
               patch.object(run,'stage',return_value=[error,error]), \
               patch.object(run,'reproduce',return_value=False), \
               patch.object(run.loop,'expected_at',return_value=None):
            d=Path(tmp)/'all'/'synthetic'
            d.mkdir(parents=True)
            (d/'specs.json').write_text(json.dumps(dict(variants=[spec,spec])))
            row=run.work(Path(tmp)/'work','synthetic',synthetic.ITEM,
                         dict(pool=[run.base.digest(code)],native=0,turns=1),ask)
            self.assertEqual(calls,[(980+i,8192) for i in range(10)])
            self.assertEqual(row['attempts'],10)
            self.assertEqual(len(row['history']),11)
            self.assertEqual(row['selected'],row['original'])

    def test_two_specs_one_real_counterexample(self):
        spec=synthetic.definition()
        code=synthetic.CODE.replace("3'd2","3'd3")
        with TemporaryDirectory() as tmp:
            rows=run.stage(Path(tmp),'synthetic',synthetic.ITEM,code,[spec,spec])
            self.assertEqual([v['status'] for v in rows],['counterexample']*2)
            self.assertEqual(rows[0]['witness'],rows[1]['witness'])
