"""Temporary UI acceptance server. No real external API or user database access."""
import json
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tests_v2.support import APIClient, Clock, FakeHTTP, SemanticScholarLimiter, A, C, D, E, F, record
import app_v2


if __name__ == '__main__':
    os.environ['OPENAI_API_KEY']='test-only'
    os.environ['OPENAI_BASE_URL']='https://api.openai.com/v1'
    os.environ['SEMANTIC_SCHOLAR_API_KEY']='test-only'
    directory=tempfile.TemporaryDirectory(prefix='paper-atlas-v2-preview-')
    root=Path(directory.name)
    http,clock=FakeHTTP(),Clock()
    http.records[A]['venue']='Conference on Agent Research'
    http.records[D].update(abstract=None,publicationDate=None)
    http.related_overrides[(A,'citations',C)] = {'abstract':None}
    http.records[E]=record(E,references=[F])
    http.records[F]=record(F)
    http.truncate[(E,'references')]=0
    http.judgment_votes['Paper D']=[True,False,False]
    G,H,I,J,K=(digit*40 for digit in '12345')
    http.records[G]=record(G,'Metadata G',references=[H],citationCount=5,publicationDate='2025-06-01')
    http.records[H]=record(H,'Metadata H',citationCount=5,publicationDate=None)
    http.records[I]=record(I,'Metadata I',citationCount=5,publicationDate='2025-06-01',abstract=None)
    http.records[J]=record(J,'Metadata J',citationCount=5,publicationDate='2024-06-01')
    http.records[K]=record(K,'Metadata K',citationCount=2,publicationDate='2025-06-01')
    for pid,venue in ((G,'Conference <Agent> & "Research"'),(H,'ICLR'),(I,'NeurIPS'),(J,'ICLR')):
        http.records[pid]['venue']=venue
    for pid, author_id in ((G,'high'),(H,'low'),(I,'high'),(J,None),(K,'zero')):
        http.records[pid]['authors'] = [{'authorId':'first','name':'First Author'},
                                      {'authorId':author_id,'name':'Last Author'}]
    http.authors = {identifier:{'authorId':identifier,'name':'Last Author','citationCount':count}
                    for identifier,count in (('high',1000),('low',999),('zero',0))}
    http.records[C].update(venue='Conference on Agent Memory',
        authors=[{'authorId':'zero','name':'Zero Citation Author'}, {'authorId':'high','name':'Last Author'}])
    http.records[D].update(venue='Journal of Agent Evaluation',
        authors=[{'authorId':'high','name':'Last Author'}])
    def client(store):
        return APIClient(store,SemanticScholarLimiter(root/'rate.sqlite3',clock=clock.time,sleep=clock.sleep),http,clock.sleep,clock=clock.time)
    server=app_v2.create_server(0,root/'v2.sqlite3',client)
    print(json.dumps({'url':f'http://127.0.0.1:{server.server_port}','storage':str(root)}),flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close();directory.cleanup()
