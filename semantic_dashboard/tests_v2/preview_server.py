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
    http.records[D].update(abstract=None,publicationDate=None)
    http.related_overrides[(A,'citations',C)] = {'abstract':None}
    http.records[E]=record(E,references=[F])
    http.records[F]=record(F)
    http.truncate[(E,'references')]=0
    def client(store):
        return APIClient(store,SemanticScholarLimiter(root/'rate.sqlite3',clock=clock.time,sleep=clock.sleep),http,clock.sleep,clock=clock.time)
    server=app_v2.create_server(0,root/'v2.sqlite3',client)
    print(json.dumps({'url':f'http://127.0.0.1:{server.server_port}','storage':str(root)}),flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close();directory.cleanup()
