"""Synthetic counterexample-driven edits, including misleading Python feedback."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import cegis_loop as loop
import test_upgrade as comb
import test_cegis_state as seq


def partner(rate=1.):
    return SimpleNamespace(original=0.8,observe=lambda w:w['rtl'],agreement=lambda code:rate)


class Repair(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.prompts=[]

    def answer(self,code):
        def ask(path,prompt,seed,limit):
            self.prompts.append(prompt)
            return '```verilog\n'+code+'\n```'
        return ask

    def test_full_comb(self):
        model=comb.definition()
        result=loop.trajectory(self.root,'synthetic',comb.ITEM,comb.CODE.replace("3'd2","3'd3"),
                               [model,model],partner(),self.answer(comb.CODE))
        self.assertEqual(result['reason'],'accepted',result)
        self.assertEqual(len(self.prompts),1)
        self.assertIn(comb.ITEM['question'],self.prompts[0])
        for key in ['current','inputs','actual','expected','other_reading','paired_python']:
            self.assertIn(key,self.prompts[0])
        for i in range(2):
            for n in 'AB':
                self.assertEqual((self.root/f'rtl_{i}'/n/'Spec.lean').read_text(),model)

    def test_full_sequence(self):
        result=loop.trajectory(self.root,'synthetic',dict(seq.ITEM,question='Apply the pigment rule.'),
                               seq.FAULT,[seq.MODEL]*2,partner(),self.answer(seq.DESIGN))
        self.assertEqual(result['reason'],'accepted',result)
        self.assertIn('"rows"',self.prompts[0])
        self.assertTrue((self.root/'rtl_1/A/Proof.lean').is_file())

    def test_guards(self):
        for status in [['proved'],['bounded','proved'],['proved','unknown'],['invalid']]:
            self.assertNotIn(loop.decide(status),('repair','review'))
        self.assertEqual(loop.decide(['unknown','counterexample']),'repair')
        error=dict(status='counterexample',witness={'inputs':{'stamp':0,'ink':1},
                                                   'rtl':{'parcel':2},'spec':{'parcel':1}})
        fake=dict(status='proved')
        for name,results,rate,passes in [
            ('budget',[[error]]*4,1.,True),('regression',[[error],[fake,fake]],1.,False),
            ('python_regression',[[error],[fake,fake]],0.1,True),
            ('missing_second',[[error],[fake]],1.,True)]:
            with self.subTest(name=name), patch.object(loop,'stage',side_effect=results), \
                   patch.object(loop,'expected_at',return_value=None),patch.object(loop,'holds',return_value=passes):
                models=[comb.definition()]*(1 if name=='missing_second' else 2)
                row=loop.trajectory(self.root/name,'test',comb.ITEM,comb.CODE,models,partner(rate),
                                    self.answer(comb.CODE))
                self.assertEqual(row['reason'],name)
                self.assertEqual(row['selected'],row['original'])
                self.assertEqual(row['attempts'],len(results)-1)
                if name=='budget':
                    self.assertEqual(self.prompts[-1].count('"revision"'),3)

    def test_incompatible_reset_conventions(self):
        wrong=dict(status='counterexample',witness=dict(rows=[{'clr_n':0,'code':0}],
                   spec={'pigment':1},rtl={'pigment':0}))
        proof=dict(status='proved')
        with patch.object(loop,'stage',side_effect=[[wrong],[proof,proof]]), \
                patch.object(loop,'expected_at',return_value=None):
            out=loop.trajectory(self.root,'test',dict(seq.ITEM,question='Match pigment.'),
                seq.FAULT,[seq.MODEL,dict(seq.MODEL,reset=['clr_n',1])],partner(),self.answer(seq.DESIGN))
        self.assertEqual(out['reason'],'reset_conflict')
        self.assertEqual(out['selected'],out['original'])
