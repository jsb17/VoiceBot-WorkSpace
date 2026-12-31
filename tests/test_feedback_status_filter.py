import sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from workspace_feedback import FeedbackStore,FeedbackError

class FeedbackFilterTests(unittest.TestCase):
 def test_status_and_service_filters_preserve_global_badge_and_ownership(self):
  with tempfile.TemporaryDirectory() as folder:
   store=FeedbackStore(Path(folder)/'feedback.sqlite3')
   def add(n):return store.submit({'request_id':f'filter-fixture-{n:08d}','email':'writer@example.test','message':'합성 의견','service_id':'workspace'},False,[],owner='fixture-owner-browser')
   a=add(1);add(2);store.complete({'id':a['id']},True)
   for status,want in [('completed',1),('pending',1),('',2)]:
    value=store.list(True,status=status);self.assertEqual(value['total'],want);self.assertEqual(value['unresolved_total'],1)
   self.assertEqual(store.list(True,service_id='missing',status='pending')['total'],0)
   self.assertEqual(store.list(True,offset=1,limit=1,status='completed')['items'],[])
   with self.assertRaises(FeedbackError):store.list(True,status='invalid')
   with self.assertRaises(FeedbackError):store.list(False,status='completed')

if __name__=='__main__':unittest.main()
