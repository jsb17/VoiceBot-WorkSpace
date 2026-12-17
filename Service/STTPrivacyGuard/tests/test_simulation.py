import json,tempfile,threading,unittest
from pathlib import Path
from unittest.mock import patch
from guard.simulation import Simulation,SCENARIOS
from guard.storage import Store

class SimulationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.cancel=threading.Event()
    def tearDown(self):self.temp.cleanup()
    def run_demo(self,scenario='single',custom='ON'):
        demo=Simulation(self.root/'simulations',scenario,{'custom':custom})
        for step in range(4):demo.perform(step,self.cancel)
        return demo
    def test_real_outputs_all_scenarios(self):
        for scenario,_,_ in SCENARIOS:
            demo=self.run_demo(scenario)
            self.assertTrue(demo.report_path.is_file())
            self.assertEqual(json.loads((demo.folder/'시연상태.json').read_text('utf-8'))['status'],'complete')
            self.assertTrue((demo.output_dir/'가상상담_수정결과.txt').exists())
            self.assertNotIn('2345-6789',demo.checked['output'])
            self.assertIn('전원 버튼',demo.checked['output'])
    def test_custom_on_off_and_duplicate(self):
        on=self.run_demo('custom');off=self.run_demo('custom','OFF')
        self.assertNotIn('VXDEMO-ALPHA',on.checked['output']);self.assertIn('VXDEMO-ALPHA',off.checked['output'])
        self.assertEqual(on.duplicate_count,1)
    def test_four_real_document_outputs(self):
        demo=self.run_demo('documents');report=demo.folder_result['report']
        self.assertEqual(report['completed'],4);self.assertEqual(report['failed'],0)
        folder=Path(demo.folder_result['folder'])
        self.assertEqual({Path(row['output']).suffix for row in report['results']},{'.docx','.xlsx','.txt','.csv'})
        self.assertTrue(all((folder/row['output']).exists() for row in report['results']))
    def test_repeat_and_operational_criteria_preserved(self):
        store=Store(self.root/'operational');before=store.snapshot()
        one=self.run_demo('custom');two=self.run_demo('custom','OFF')
        self.assertNotEqual(one.folder,two.folder);self.assertTrue(one.report_path.exists())
        self.assertEqual(before,store.snapshot());self.assertFalse(store.config['auto_update'])
    def test_cancel_is_not_success(self):
        demo=Simulation(self.root,'single',{})
        self.cancel.set()
        with self.assertRaises(InterruptedError):demo.perform(0,self.cancel)
        self.assertEqual(demo.stage,0);self.assertFalse(demo.report_path.exists())
        self.assertEqual(json.loads((demo.folder/'시연상태.json').read_text('utf-8'))['status'],'cancelled')
    def test_failure_not_faked_and_order_checked(self):
        demo=Simulation(self.root,'single',{})
        with self.assertRaises(ValueError):demo.perform(2,self.cancel)
        demo.perform(0,self.cancel)
        with patch('guard.simulation.read_records',side_effect=OSError('시연 읽기 오류')):
            with self.assertRaises(OSError):demo.perform(1,self.cancel)
        self.assertEqual(demo.stage,1);self.assertFalse(demo.report_path.exists())
        self.assertEqual(json.loads((demo.folder/'시연상태.json').read_text('utf-8'))['status'],'failed')
    def test_late_cancel_does_not_publish_complete_report(self):
        demo=Simulation(self.root,'single',{})
        for step in range(3):demo.perform(step,self.cancel)
        original=demo.export
        def cancelled_export(cancel):
            result=original(cancel);cancel.set();return result
        with patch.object(demo,'export',cancelled_export):
            with self.assertRaises(InterruptedError):demo.perform(3,self.cancel)
        self.assertFalse(demo.report_path.exists());self.assertEqual(demo.stage,3)
    def test_invalid_criteria_rejected(self):
        with self.assertRaises(ValueError):Simulation(self.root,'custom',{'custom':'invalid'})

if __name__=='__main__':unittest.main()
