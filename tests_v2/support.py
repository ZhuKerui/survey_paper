import copy
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
from urllib.parse import parse_qs, unquote, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paper_atlas_v2.api import APIClient
from paper_atlas_v2.storage import Store
from paper_atlas_v2.workflow import Service
from paper_atlas_v2.rate_limit import SemanticScholarLimiter

A, B, C, D, E, F = (character*40 for character in 'abcdef')


def record(paper_id, title=None, references=None, citations=None, **extra):
    references, citations = references or [], citations or []
    return {'paperId':paper_id, 'title':title or 'Paper '+paper_id[0].upper(),
            'url':'https://www.semanticscholar.org/paper/'+paper_id, 'abstract':'Abstract for '+paper_id[0],
            'publicationDate':'2025-09-12', 'referenceCount':len(references), 'citationCount':len(citations),
            'references':[{'paperId':pid} if pid else {'paperId':None} for pid in references],
            'citations':[{'paperId':pid} if pid else {'paperId':None} for pid in citations], **extra}


class Response(io.BytesIO):
    status = 200
    def __init__(self, data):
        super().__init__(json.dumps(data, ensure_ascii=False).encode())


class PDFResponse(io.BytesIO):
    def __init__(self, data=b'%PDF-1.7\nMock paper\n%%EOF\n', headers=None):
        super().__init__(data)
        self.headers = {'Content-Type':'application/pdf', 'Content-Length':str(len(data)), **(headers or {})}


def chat_response(votes):
    return {'choices':[{'index':index, 'finish_reason':'stop' if type(vote) is bool else 'length',
                        'message':{'role':'assistant', 'content':json.dumps({'relevant':vote, 'reason':'模拟判断'})}}
                       for index, vote in enumerate(votes)]}


class Clock:
    def __init__(self):
        self.now = 1000.0
        self.lock = threading.Lock()
    def time(self):
        with self.lock:
            return self.now
    def sleep(self, seconds):
        with self.lock:
            self.now += seconds


class FakeHTTP:
    def __init__(self):
        self.records = {A:record(A, references=[B], citations=[C]), B:record(B, references=[D], citations=[A]),
                        C:record(C, references=[A], citations=[]), D:record(D), E:record(E), F:record(F)}
        self.aliases = {'DOI:10.1/a':A, 'ARXIV:1234.56789':A}
        self.authors = {}
        self.calls, self.search_results = [], {}
        self.truncate, self.unavailable = {}, set()
        self.related_overrides = {}
        self.page_size = 1000
        self.hook = None
        self.judgments = []
        self.judgment_votes = {}
        self.pdf_calls, self.pdf_responses = [], {}
    def __call__(self, request, timeout=None):
        if request.get_header('Accept') == 'application/pdf':
            self.pdf_calls.append(request)
            result = self.pdf_responses.get(request.full_url)
            if isinstance(result, Exception):
                raise result
            if callable(result):
                return result(request)
            return PDFResponse() if result is None else result
        url = urlparse(request.full_url)
        params = {key:values[0] for key,values in parse_qs(url.query).items()}
        path = url.path.removeprefix('/graph/v1')
        payload = json.loads(request.data) if request.data is not None else None
        call = {'method':request.get_method(), 'path':path, 'params':params, 'payload':payload}
        self.calls.append(call)
        if self.hook:
            result = self.hook(call)
            if result is not None:
                return Response(result)
        def related(row, seed, kind, fields):
            if not row or not row.get('paperId'):
                return copy.deepcopy(row)
            pid = row['paperId']
            paper = {**self.records.get(pid, {}), **row,
                     **self.related_overrides.get((seed, kind, pid), {})}
            return {key:copy.deepcopy(value) for key,value in paper.items() if key in fields or key=='paperId'}
        def selected(identifier):
            paper = copy.deepcopy(self.records.get(self.aliases.get(identifier, identifier)))
            if paper is None:
                return None
            if 'references.paperId' not in params.get('fields',''):
                paper.pop('references', None)
                paper.pop('citations', None)
            else:
                for kind in ('references', 'citations'):
                    fields = [f.split('.',1)[1] for f in params['fields'].split(',') if f.startswith(kind+'.')]
                    paper[kind] = [related(row, paper['paperId'], kind, fields) for row in paper[kind]]
                    if (paper['paperId'],kind) in self.unavailable:
                        paper[kind] = None
                    elif (paper['paperId'],kind) in self.truncate:
                        paper[kind] = paper[kind][:self.truncate[(paper['paperId'],kind)]]
            return paper
        if path == '/paper/batch':
            return Response([selected(pid) for pid in payload['ids']])
        if path == '/author/batch':
            return Response([self.authors.get(author_id) for author_id in payload['ids']])
        if path == '/paper/search':
            query = params['query']
            data = self.search_results.get(query)
            if data is None:
                data = [p for p in self.records.values() if p['title'].casefold() == query.casefold()]
            return Response({'data':[{k:v for k,v in copy.deepcopy(p).items() if k not in ('references','citations')} for p in data]})
        pieces = path.split('/')
        if len(pieces) >= 3 and pieces[1] == 'paper':
            pid = unquote(pieces[2])
            if len(pieces) == 3:
                return Response(selected(pid))
            kind = pieces[3]
            if (pid,kind) in self.unavailable:
                return Response({'data':None})
            rows = self.records[pid][kind]
            offset = int(params['offset'])
            limit = min(int(params['limit']), self.page_size)
            field = 'citedPaper' if kind == 'references' else 'citingPaper'
            page = {'data':[{field:related(p,pid,kind,params['fields'].split(','))} for p in rows[offset:offset+limit]]}
            if offset+limit < len(rows):
                page['next'] = offset+limit
            return Response(page)
        if url.path == '/v1/models':
            return Response({'data':[{'id':'gpt-6-luna'}]})
        if url.path == '/v1/chat/completions':
            paper = json.loads(payload['messages'][1]['content'])
            self.judgments.append(payload)
            votes = self.judgment_votes.get(paper['title'], [paper['title'] != 'Paper C'] * payload['n'])
            return Response(chat_response(votes))
        raise AssertionError('Unexpected endpoint '+path)


class Harness:
    def __init__(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.store = Store(self.root/'v2.sqlite3')
        self.http, self.clock = FakeHTTP(), Clock()
        self.limiter = SemanticScholarLimiter(self.root/'rate.sqlite3', clock=self.clock.time, sleep=self.clock.sleep)
        self.client = APIClient(self.store, self.limiter, self.http, self.clock.sleep, clock=self.clock.time)
        self.service = Service(self.store, self.client, self.root/'exports')
        self.workspace = self.store.create_workspace('Test workspace')
        self.id = self.workspace['id']
    def close(self):
        for runtime in list(self.service.active.values()):
            runtime['cancel'].set()
            if runtime.get('thread'):
                runtime['thread'].join(5)
        self.directory.cleanup()
    def run(self, kind, params=None):
        return self.service.start(self.id, kind, params, background=False)
    def get(self):
        return self.store.get_workspace(self.id)
    def import_ids(self, *ids):
        return self.run('import', {'papers':[{'title':self.http.records[pid]['title'],'paperId':pid} for pid in ids]})
    def filter(self, **extra):
        return self.run('filter', {'researchQuestion':{'title':'Test label','summary':'Test query'},'model':'gpt-6-luna',**extra})
    def score_imported_for_export(self):
        """Seed completed AI scores for fixtures testing export rather than AI requests."""
        self.service.save_prefilter(self.id, {'includeImported':True})
        for paper in self.get()['papers'].values():
            if paper.imported:
                self.store.edit_paper(self.id, paper.paper_id,
                    lambda p:p.set_assessment({'relevant':True,'includeImported':True}))
