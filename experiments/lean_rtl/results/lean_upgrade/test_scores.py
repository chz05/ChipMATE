"""Small synthetic fixtures for the public report. No model or evaluation access."""
import csv
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

if __package__:
    from . import scores
else:
    import scores


def encode(items):
    stream=StringIO(newline='')
    w=csv.DictWriter(stream,fieldnames=list(items[0].keys()),lineterminator='\n')
    w.writeheader()
    w.writerows(items)
    return stream.getvalue().encode()


def digest(raw):
    return sha256(raw).hexdigest()


class Archive(unittest.TestCase):
    def setUp(self):
        private=TemporaryDirectory()
        self.addCleanup(private.cleanup)
        self.folder=Path(private.name)/'lean_upgrade'
        self.folder.mkdir()
        self.rows=[]
        prior=[]
        old=[]
        for suite,quantity in scores.SIZES.items():
            for i in range(quantity):
                key=f'{suite}/fixture{i}'
                old.append(dict(task=key,native=0,outcomes='mismatch|pass|compiler_crash'))
                prior.append(dict(task=key,C='0',clocked='1',spec_C='0',proof_C='0',
                                  agreement_C='0',bounded_C='0'))
                row=dict(task=key,attribution='none',repair='none')
                row.update(dict.fromkeys(scores.LAYOUT,0))
                for k in ('recovered','route_attempt','route_proved','reset_proved',
                          'route_refuted','long_agreed','decomp_agreed'):
                    row[k]=0
                for stage in scores.CHOICES:
                    row[stage]=0
                    row[stage+'_pass']=0
                    if stage!='baseline':
                        row.update({stage+'_'+flag:0 for flag in scores.FLAGS})
                self.rows.append(row)
        self.info={}
        for dirname,label,items in [('lean_select','pool',old),('lean_examples','prior',prior)]:
            f=self.folder.parent/dirname
            f.mkdir()
            (f/'tasks.csv').write_bytes(encode(items))
            self.info[label]=digest(encode(items))
        self.jobs=[dict(task=self.rows[0]['task'],phase='cap',channel='C',reading='0',stage='whole',
                        finish='length',tokens=16384,result='limit')]

    def report(self):
        files={'tasks.csv':encode(self.rows),'requests.csv':encode(self.jobs)}
        self.info['sha256']={k:digest(v) for k,v in files.items()}
        return scores.report(self.info,files,self.folder)

    def test_valid_switch(self):
        for name in ['import','witness']:
            self.rows[0][name]=1
            for field in ('spec','agreement','proved','pass'):
                self.rows[0][name+'_'+field]=1
        data=self.report()
        self.assertEqual(data['all']['n'],297)
        self.assertEqual(data['all']['import']['gained'],1)
        self.assertEqual(data['all']['witness']['gained'],0)
        self.assertEqual(data['all']['witness']['proved_pass'],1)
        self.assertEqual(data['other141']['gain_vs_baseline'],0)
        self.assertEqual(data['requests']['cap']['clipped'],1)
        self.assertIn('0.34%',scores.markdown(data))

    def test_supplement_deduplicates_and_skips_unselected_designs(self):
        self.rows[0].update(witness=1,witness_spec=1,witness_agreement=1,witness_proved=1,
                            witness_pass=1,layout_checks=2,layout_proved=2,layout_selected=1)
        self.rows[1].update(witness_spec=1,layout_checks=1,layout_proved=1,layout_selected=1)
        self.rows[2].update(layout_checks=1,layout_proved=1)
        self.rows[3].update(layout_checks=2,layout_cex=1,layout_selected_cex=1)
        out=self.report()['all']
        self.assertEqual(out['layout']['combined_proof'],2)
        self.assertEqual(out['layout']['combined_proof_pass'],1)
        self.assertEqual(out['layout']['layout_checks'],6)
        self.assertEqual(out['layout']['layout_proved'],4)
        self.assertEqual(out['witness']['proved'],1)

    def test_reject_unsubstantiated_supplement(self):
        self.rows[0]['layout_selected']=1
        with self.assertRaises(ValueError):
            self.report()

    def test_require_proof_for_switch(self):
        self.rows[0].update(witness=1,witness_pass=1)
        with self.assertRaises(ValueError):
            self.report()

    def test_require_matching_outcome(self):
        self.rows[3]['long_pass']=1
        with self.assertRaises(ValueError):
            self.report()

    def test_reject_missing_grade(self):
        self.rows[0]['witness']=2
        with self.assertRaises(ValueError):
            self.report()

    def test_reject_duplicate_request(self):
        self.jobs*=2
        with self.assertRaises(ValueError):
            self.report()

    def test_reject_disappearing_proof(self):
        self.rows[10].update(long_proved=1,long_spec=1)
        with self.assertRaises(ValueError):
            self.report()


if __name__=='__main__':
    unittest.main()
