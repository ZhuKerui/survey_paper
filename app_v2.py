#!/usr/bin/env python3
"""Paper Atlas v3: import, discover, screen, inspect, export and extract papers."""
import argparse
from email import policy
from email.parser import BytesParser
import json
import os
from pathlib import Path
import shutil
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from paper_atlas_v2.api import APIClient, UpstreamError
from paper_atlas_v2.codex_agent import INSTRUCTION_MAX_BYTES
from paper_atlas_v2.paper import Paper
from paper_atlas_v2.storage import Store
from paper_atlas_v2.workflow import Service

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / 'static_v2'


def api_payload(value):
    """Expose computed paper links without persisting them or changing snapshots."""
    if isinstance(value, Paper):
        return {**value, 'pdfCandidates':value.pdf_candidates}
    if isinstance(value, dict):
        return {key:api_payload(item) for key,item in value.items()}
    if isinstance(value, list):
        return [api_payload(item) for item in value]
    return value


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    @property
    def service(self):
        return self.server.service

    def send(self, value, status=200, content_type='application/json; charset=utf-8', filename=None):
        content = value if isinstance(value, bytes) else json.dumps(api_payload(value), ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        if filename:
            self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
        try:
            self.end_headers()
            self.wfile.write(content)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def send_export(self, path):
        # PDF bundles can be large; stream them without loading the whole ZIP.
        with path.open('rb') as source:
            self.send_response(200)
            self.send_header('Content-Type', 'application/zip')
            self.send_header('Content-Length', str(os.fstat(source.fileno()).st_size))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Content-Disposition', 'attachment; filename="paper-atlas-v3.zip"')
            try:
                self.end_headers()
                shutil.copyfileobj(source, self.wfile, length=64 * 1024)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _local(self):
        host = self.headers.get('Host', '')
        if host not in (f'localhost:{self.server.server_port}', f'127.0.0.1:{self.server.server_port}'):
            raise ValueError('只允许从本地工作台访问。')
        origin = self.headers.get('Origin')
        if origin and origin != 'http://' + host:
            raise ValueError('跨来源请求已拒绝。')

    def do_GET(self):
        try:
            self._local()
            parsed = urlparse(self.path)
            query = {k:v[0] for k,v in parse_qs(parsed.query).items()}
            parts = parsed.path.strip('/').split('/')
            if parsed.path in ('/', '/app.js', '/graph.js', '/theme.js', '/style.css'):
                name = 'index.html' if parsed.path == '/' else parsed.path[1:]
                mime = 'text/html; charset=utf-8' if name.endswith('html') else 'text/javascript; charset=utf-8' if name.endswith('js') else 'text/css; charset=utf-8'
                return self.send((STATIC/name).read_bytes(), content_type=mime)
            if parsed.path == '/api/config':
                return self.send({'openai':bool(os.getenv('OPENAI_API_KEY', '').strip()),
                                  'semanticScholar':bool(os.getenv('SEMANTIC_SCHOLAR_API_KEY', '').strip()),
                                  'semanticScholarInterval':self.service.client.limiter.get_interval(),
                                  'defaultModel':'gpt-6-luna', 'version':3})
            if parsed.path == '/api/models':
                result = self.service.client.openai('/models')
                return self.send({'models':sorted(m['id'] for m in result.get('data', []) if m['id'].startswith(('gpt-', 'chatgpt-', 'o1', 'o3', 'o4')))})
            if parsed.path == '/api/workspaces':
                return self.send(self.service.store.list_workspaces())
            if len(parts) == 3 and parts[:2] == ['api', 'workspaces']:
                return self.send(self.service.store.get_workspace(parts[2]))
            if parsed.path == '/api/tasks':
                return self.send(self.service.task_list(query.get('workspaceId', ''), query.get('kind') == 'filter'))
            if len(parts) == 3 and parts[:2] == ['api', 'tasks']:
                return self.send(self.service.task_details(parts[2]))
            if len(parts) == 3 and parts[:2] == ['api', 'filter-scores']:
                return self.send(self.service.filter_scores(parts[2], query.get('workspaceId', '')))
            if len(parts) == 3 and parts[:2] == ['api', 'history']:
                return self.send(self.service.task_details(parts[2], include_results=True))
            if len(parts) == 3 and parts[:2] == ['api', 'inspections']:
                return self.send(self.service.inspection_graph(parts[2]))
            if parsed.path == '/api/extractions/status':
                return self.send(self.service.agent.status())
            if len(parts) == 3 and parts[:2] == ['api', 'extractions']:
                result = self.service.extraction_result(parts[2])
                content = json.dumps(result, ensure_ascii=False, allow_nan=False).encode('utf-8')
                return self.send(content, filename='paper-atlas-extraction.json')
            if len(parts) == 4 and parts[:2] == ['api', 'exports'] and parts[3] == 'snapshot':
                task = self.service.store.get_task(parts[2], include_results=False)
                snapshot = self.service.store.export_snapshot(task['id'], final=True)
                if task['kind'] != 'export' or task['status'] != 'completed' or snapshot is None:
                    raise ValueError('导出快照尚未完成。')
                return self.send(snapshot)
            if len(parts) == 3 and parts[:2] == ['api', 'exports']:
                task = self.service.store.get_task(parts[2], include_results=False)
                if task['kind'] != 'export' or task['status'] != 'completed':
                    raise ValueError('导出尚未成功完成，不能下载未完成的文件。')
                return self.send_export(self.service.export_path(parts[2]))
            return self.send({'error':'Not found'}, 404)
        except Exception as exc:
            self.send({'error':str(exc), **({'upstreamStatus':exc.status} if isinstance(exc, UpstreamError) else {})}, 400)

    def _extraction_upload(self, workspace_id, length):
        if not 0 < length <= INSTRUCTION_MAX_BYTES + 65536:
            raise ValueError('任务说明文件最大 20 MiB。')
        content_type = self.headers['Content-Type']
        if '\r' in content_type or '\n' in content_type:
            raise ValueError('上传请求格式无效。')
        envelope = b'Content-Type: ' + content_type.encode('ascii') + b'\r\n\r\n'
        message = BytesParser(policy=policy.default).parsebytes(envelope + self.rfile.read(length))
        parts = list(message.iter_parts())
        fields = {part.get_param('name', header='Content-Disposition'):part for part in parts}
        if message.defects or len(parts) != 2 or fields.keys() != {'params', 'instructions'}:
            raise ValueError('请上传一份任务说明文件和抽取设置。')
        params = json.loads(fields['params'].get_payload(decode=True) or b'')
        if not isinstance(params, dict):
            raise ValueError('抽取设置必须是对象。')
        upload = fields['instructions']
        return self.service.start(workspace_id, 'extract', params,
                                  instruction_upload=(upload.get_filename(), upload.get_payload(decode=True)))

    def do_POST(self):
        try:
            self._local()
            length = int(self.headers.get('Content-Length', 0))
            parts = urlparse(self.path).path.strip('/').split('/')
            if (len(parts) == 4 and parts[:2] == ['api', 'workspaces'] and parts[3] == 'extract'
                    and self.headers.get_content_type() == 'multipart/form-data'):
                return self.send(self._extraction_upload(parts[2], length))
            if not 0 < length <= 20_000_000:
                raise ValueError('请求体为空或超过 20 MB。')
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError('请求体必须是对象。')
            if parts == ['api', 'workspaces']:
                return self.send(self.service.store.create_workspace(body.get('name', '论文工作区')))
            if parts == ['api', 'settings']:
                return self.send({'semanticScholarInterval':self.service.client.limiter.set_interval(body.get('semanticScholarInterval'))})
            if len(parts) == 4 and parts[:2] == ['api', 'workspaces']:
                workspace_id, action = parts[2:]
                if action == 'delete':
                    return self.send(self.service.delete_workspace(workspace_id))
                if action == 'prefilter':
                    return self.send(self.service.save_prefilter(workspace_id, body))
                if action in ('import', 'refresh', 'discover', 'filter', 'inspect', 'export', 'extract'):
                    return self.send(self.service.start(workspace_id, action, body))
                if action == 'resolve':
                    return self.send(self.service.resolve_import(workspace_id, body.get('rowId'), body.get('paperId'),
                                                                 body.get('replacement'), body.get('ignore') is True))
                if action == 'review':
                    return self.send(self.service.review(workspace_id, body.get('paperId'), body.get('accepted')))
                if action == 'metadata':
                    return self.send(self.service.edit_metadata(workspace_id, body.get('paperId'), body.get('values', {})))
            if len(parts) == 4 and parts[:2] == ['api', 'tasks']:
                if parts[3] == 'cancel':
                    return self.send(self.service.cancel(parts[2]))
                if parts[3] == 'resume':
                    return self.send(self.service.resume(parts[2]))
                if parts[3] == 'delete':
                    return self.send(self.service.delete_history(parts[2]))
                if parts[3] == 'restore':
                    return self.send(self.service.restore_filter(parts[2]))
            return self.send({'error':'Not found'}, 404)
        except Exception as exc:
            self.send({'error':str(exc), **({'upstreamStatus':exc.status} if isinstance(exc, UpstreamError) else {})}, 400)


def create_server(port=8766, db_path=None, client_factory=None, agent=None):
    store = Store(db_path or ROOT / 'data' / 'dashboard_v3.sqlite3')
    client = client_factory(store) if client_factory else APIClient(store)
    server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    server.service = Service(store, client, agent=agent)
    server.daemon_threads = True
    return server


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8766)
    parser.add_argument('--db', type=Path, help='独立 v3 数据库路径，默认 data/dashboard_v3.sqlite3')
    args = parser.parse_args()
    server = create_server(args.port, args.db)
    print(f'Paper Atlas v3: http://127.0.0.1:{server.server_port}/', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.service.stop_extractions()
        server.server_close()
