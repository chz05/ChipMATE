import unittest
from paired_agreement import choose, joint_rate


class AgreementTest(unittest.TestCase):
    def test_port_and_joint_agreement(self):
        left = [dict(a=1,b=0),dict(a=1,b=1)]
        right = [dict(a=1,b=0),dict(a=1,b=0)]
        self.assertEqual(joint_rate([('a',1),('b',1)],left,right),.5)
        self.assertEqual(joint_rate([('a',1)],left,right),1.)
        self.assertEqual(joint_rate([('b',1)],left,right),.5)
        left[0]['a'] = right[0]['a'] = None
        self.assertEqual(joint_rate([('a',1),('b',1)],left,right),0.)
        with self.assertRaises(ValueError):
            joint_rate([('a',1)],left,right[:1])

    def test_ties_and_fallback(self):
        self.assertEqual(choose([(.5,[0,0],'v1'),(.5,[1,0],'v2')])[2],'v1')
        self.assertEqual(choose([(-1.,[0,2],'v1'),(-1.,[1,2],'v2'),(-1.,[2,2],'')])[2],'v2')


if __name__=='__main__':
    unittest.main()
