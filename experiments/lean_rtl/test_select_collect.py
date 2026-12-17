"""Recovery guards tested on synthetic source only."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from select_collect import independent_error


class Guard(unittest.TestCase):
    @patch('select_collect.isolated.run')
    def test_no_launch_for_valid_source(self,run):
        self.assertFalse(independent_error(b'module m(input a,output y); assign y=a; endmodule'))
        run.assert_not_called()

    @patch('select_collect.isolated.run')
    def test_requires_consistent_crash(self,run):
        bad=b'module m(input a,output y); assign y = ; endmodule'
        for rc,err,expected in ((139,b'Segmentation fault',True),(139,b'',False),
                                (1,b'Segmentation fault',False),(0,b'',False)):
            run.return_value=SimpleNamespace(returncode=rc,stderr=err)
            self.assertEqual(independent_error(bad),expected)
