import json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'skills/agent-packaging/scripts'))
import evaluate as ev

class Evaluation(unittest.TestCase):
    def test_mining(self):
        with tempfile.TemporaryDirectory() as tmp:
            f=Path(tmp)/'example.jsonl'
            events=[{'message':{'role':'user','content':[{'type':'text','text':'save and save private-data'}]}},
                    {'type':'compaction'},{'role':'toolResult','isError':True},
                    {'role':'assistant','content':[{'type':'toolCall','name':'bash','arguments':'private-data'}]}]
            f.write_text(''.join(json.dumps(e)+'\n' for e in events))
            r=ev.inspect([f,f])
            self.assertEqual(r['sessions_with'],dict(save=1,recovery=1,compact=1))
            self.assertEqual(r['tools'],{'bash':1})
            self.assertNotIn('private-data',json.dumps(r))

    def test_failures(self):
        def side(v):
            return [dict(id='a',model='test',checks={'c':v})]
        for x,y,s in [(True,False,'regression'),(False,False,'both failed'),(False,True,'baseline failed')]:
            self.assertEqual(ev.compare(side(x),side(y))['differences'][0][-1],s)
        with self.assertRaises(ValueError):
            ev.compare(side(True),[])

    def test_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            (root/'fixture').write_text('updated')
            step=dict(contains=['four'],files={'fixture':['updated']},call_contains=['count.py'])
            self.assertTrue(all(ev.check_step(step,'FOUR',['python count.py'],root).values()))
            self.assertFalse(all(ev.check_step(step,'FOUR',[],root).values()))
            with self.assertRaises(ValueError):
                ev.check_step(dict(files={'../outside':[]}),'',[],root)
