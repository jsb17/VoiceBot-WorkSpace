from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality.collector import ready_aicc_download

class SelectionTests(unittest.TestCase):
    def test_enabled_button_does_not_change_selection(self):
        page=MagicMock();button=MagicMock();button.is_enabled.return_value=True
        self.assertFalse(ready_aicc_download(page,button)['selected_all']);page.get_by_role.assert_not_called()
    def test_header_select_all_enables_download(self):
        page=MagicMock();button=MagicMock();button.is_enabled.side_effect=[False,True]
        header=page.get_by_role.return_value;header.count.return_value=1;header.is_visible.return_value=True;header.is_enabled.return_value=True
        self.assertTrue(ready_aicc_download(page,button)['selected_all']);header.check.assert_called_once_with(timeout=10000)
    def test_loading_waits_without_checking_arbitrary_rows(self):
        page=MagicMock();button=MagicMock();button.is_enabled.side_effect=[False,False,True];page.get_by_role.return_value.count.return_value=0;page.get_by_role.return_value.get_by_role.return_value.count.return_value=0
        self.assertFalse(ready_aicc_download(page,button)['selected_all']);page.get_by_role.return_value.check.assert_not_called()
    def test_empty_result_reports_disabled_and_never_clicks_download(self):
        page=MagicMock();button=MagicMock();button.is_enabled.return_value=False;page.get_by_role.return_value.count.return_value=0;page.get_by_role.return_value.get_by_role.return_value.count.return_value=0
        with patch('quality.collector.time.monotonic',side_effect=[0,1,31]),self.assertRaisesRegex(ValueError,'비활성화'):ready_aicc_download(page,button)
        button.click.assert_not_called()

if __name__=='__main__':unittest.main()
