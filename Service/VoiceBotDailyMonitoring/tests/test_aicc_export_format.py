from pathlib import Path
import sys,tempfile,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from quality.aicc import read_aicc,timestamp

class ActualExportFormatTests(unittest.TestCase):
    def test_dot_date_export_and_empty_bot_placeholders(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'aicc.csv';path.write_text('대화ID,화자,시작 일시,종료 일시,발화\na,고객,2026.12.17 10:00:00,2026.12.17 10:00:01,테스트\na,콜봇,,,\na,콜봇,2026.12.17 10:00:02,,\n',encoding='utf-8-sig')
            records,info=read_aicc(path);self.assertEqual(len(records),1);self.assertEqual(records[0]['start'],'2026.12.17 10:00:00');self.assertEqual(info['ignored_empty_utterances'],2)
    def test_milliseconds_are_preserved(self):
        original,parsed=timestamp('2026.12.17 10:00:01.123',2);self.assertEqual(parsed.microsecond,123000);self.assertEqual(original,'2026.12.17 10:00:01.123')

    def test_missing_time_is_reported_without_inventing_timestamp(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'aicc.csv';path.write_text('대화ID,화자,시작 일시,종료 일시,발화\na,콜봇,,,기록 오류\n',encoding='utf-8-sig');rows,info=read_aicc(path);self.assertIsNone(rows[0]['order']);self.assertEqual(info['missing_time_rows'],1)

if __name__=='__main__':unittest.main()
