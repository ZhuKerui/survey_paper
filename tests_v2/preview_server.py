"""Temporary UI acceptance server. No real external API or user database access."""
import json
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from tests_v2.support import APIClient, Clock, FakeHTTP, SemanticScholarLimiter, A, B, C, D, E, F, record
from paper_atlas_v2.codex_agent import CodexAgent
import app_v2


class PreviewCodex(CodexAgent):
    def status(self):
        return {'ready':True, 'message':'已使用 ChatGPT 登录 Codex（模拟）。'}

    def extract(self, path, paper, params, ctx, *, instruction_directory=None):
        ctx.check()
        if not path.read_bytes().startswith(b'%PDF-'):
            raise ValueError('PDF 无法读取。')
        if instruction_directory is not None and not any(instruction_directory.iterdir()):
            raise ValueError('任务说明文件无法读取。')
        return {'study':paper.title, 'sampleSize':None}


if __name__ == '__main__':
    os.environ['OPENAI_API_KEY']='test-only'
    os.environ['OPENAI_BASE_URL']='https://api.openai.com/v1'
    os.environ['SEMANTIC_SCHOLAR_API_KEY']='test-only'
    directory=tempfile.TemporaryDirectory(prefix='paper-atlas-v2-preview-')
    root=Path(directory.name)
    http,clock=FakeHTTP(),Clock()
    http.records[A]['venue']='Conference on Agent Research'
    http.records[A]['openAccessPdf']={'url':'https://publisher.example/a.pdf'}
    http.records[A]['citationStyles']={'bibtex':'@inproceedings{paperA, title = {Paper A}}'}
    http.records[B]['externalIds']={'ArXiv':'2501.12345'}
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
        citationStyles={'bibtex':'@inproceedings{paperC, title = {Paper C}}'},
        authors=[{'authorId':'zero','name':'Zero Citation Author'}, {'authorId':'high','name':'Last Author'}])
    http.records[D].update(venue='Journal of Agent Evaluation',
        authors=[{'authorId':'high','name':'Last Author'}])
    # A larger, internally consistent citation graph for interactive acceptance.
    demo_ids = ['6'*40, *(f'{index:040x}' for index in range(100,116))]
    demo_edges = {(demo_ids[0],pid) for pid in demo_ids[1:]}
    demo_edges.update((pid,demo_ids[index-1]) for index,pid in enumerate(demo_ids) if index>1)
    demo_edges.update((pid,demo_ids[index-3]) for index,pid in enumerate(demo_ids) if index>3)
    titles = ['Agent Research Atlas', 'Planning with Language Models', 'Memory for Autonomous Agents',
              'Grounded Tool Use', 'Learning from Interaction', 'Tools <agent> & "memory" in practice',
              'Evaluating Long-Horizon Tasks', 'Skill Discovery and Reuse', 'Reliable Agent Workflows',
              'Multi-Agent Coordination', 'Verifiable Reasoning', 'Retrieval for Research',
              'Agent Benchmarks', 'Environment Feedback', 'Human-Agent Collaboration',
              'Scalable Literature Review', 'Generalization of Agent Skills']
    for index,pid in enumerate(demo_ids):
        http.records[pid] = record(pid, titles[index],
            references=[b for a,b in sorted(demo_edges) if a==pid],
            citations=[a for a,b in sorted(demo_edges) if b==pid],
            publicationDate=f'{2020+index%7}-06-01', venue='Agent Research Conference',
            authors=[{'authorId':None,'name':['Xiangyi Li','Alice Smith','Wei Chen','Mina Park'][index%4]}],
            abstract=f'{titles[index]} studies how agents plan, use tools, and retain experience. '
                     '本文比较可复用能力、环境反馈与研究任务中的泛化表现，并报告评估边界。',
            openAccessPdf={'url':'https://publisher.example/atlas.pdf'} if index==0 else None,
            externalIds={'ArXiv':'2501.12345'} if index==2 else {})
    refresh_seed, later_citation, missing_seed = '7'*40, '8'*40, '9'*40
    http.records[refresh_seed] = record(refresh_seed, 'Refreshable Seed')
    http.records[later_citation] = record(later_citation, 'New Citing Paper')
    http.records[missing_seed] = record(missing_seed, 'Unavailable <Paper>')

    def simulate_changes(call):
        if call['path'] != '/paper/batch':
            return
        ids, fields = call['payload']['ids'], call['params']['fields']
        if refresh_seed in ids and 'citations.abstract' in fields:
            http.records[refresh_seed] = record(refresh_seed, 'Refreshable Seed', citations=[later_citation])
        if missing_seed in ids and 'references.paperId' in fields:
            http.records.pop(missing_seed, None)

    http.hook = simulate_changes
    def client(store):
        return APIClient(store,SemanticScholarLimiter(root/'rate.sqlite3',clock=clock.time,sleep=clock.sleep),http,clock.sleep,clock=clock.time)
    server=app_v2.create_server(0,root/'v2.sqlite3',client,agent=PreviewCodex())
    print(json.dumps({'url':f'http://127.0.0.1:{server.server_port}','storage':str(root)}),flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close();directory.cleanup()
