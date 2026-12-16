import unittest
import proof_report as report


def example_trace():
    tie = {'match_rate':1.0}
    equal = dict(status='proved',check=tie,example=None)
    unchecked = dict(status='unchecked',check=tie,example=None)
    error = dict(status='counterexample',check=tie,
                 example={'inputs':{'x':42},'new_input':True})
    candidate = dict(verilog=['a','b','c'],references=['h','i','j'],
                     checks=[unchecked]*3,feedback_with_witness=False)
    control = dict(rounds=[candidate],selected=[0,0],stop='random_match')
    proof = dict(rounds=[dict(candidate,checks=[error]*3,feedback_with_witness=True),
                         dict(candidate,checks=[equal]*3)],
                 selected=[1,0],witnesses=1,stop='proved_and_matched')
    return dict(arms={'control':control,'proof':proof},contract='x',
                responses={'L-901-id':1})


class TestReport(unittest.TestCase):
    def test_unique_inputs(self):
        row=report.summarize_trace(example_trace())
        self.assertEqual(row['witnesses'],1)
        self.assertEqual(row['counterexample'],3)
        self.assertEqual(row['feedback_turns'],1)
        self.assertEqual(row['accepted'],1)

    def test_different_first_turn(self):
        trace=example_trace()
        trace['arms']['proof']['rounds'][0]['references']=['other']*3
        with self.assertRaises(ValueError):
            report.summarize_trace(trace)

    def test_paired_grades(self):
        data=[]
        for i, pair in enumerate(((True,False),(False,True),(True,True))):
            item=dict(report.summarize_trace(example_trace()),task=str(i),changed=1)
            for bench in report.BENCHES:
                for arm,passed in zip(report.scoring.ARMS,(True,*pair)):
                    item[bench+'_'+arm]='pass' if passed else 'mismatch'
            data.append(item)
        result=report.summarize(data)
        self.assertEqual(result['chipmate']['gained'],['1'])
        self.assertEqual(result['chipmate']['lost'],['0'])
        self.assertEqual(result['verilogeval']['accepted_but_failed'],['0'])
        self.assertEqual(result['logical_calls'],dict(proof=39,control=18))


if __name__=='__main__':
    unittest.main()
