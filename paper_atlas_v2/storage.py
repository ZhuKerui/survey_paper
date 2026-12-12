"""Paper Atlas v3 workspace, paper, task, and checkpoint persistence."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
import threading
import time
import uuid

from .paper import Paper
from .filters import prefilter_filters


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as connection:
            connection.executescript('''
                CREATE TABLE IF NOT EXISTS workspaces (id TEXT PRIMARY KEY, updated REAL NOT NULL, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS papers (workspace_id TEXT NOT NULL, paper_id TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY(workspace_id,paper_id));
                CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, created REAL NOT NULL, deleted INTEGER NOT NULL DEFAULT 0, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS task_results (task_id TEXT NOT NULL, paper_id TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY(task_id,paper_id));
                CREATE TABLE IF NOT EXISTS extraction_files (task_id TEXT PRIMARY KEY, content BLOB NOT NULL);
                DROP TABLE IF EXISTS cache;
                DROP TABLE IF EXISTS cache_state;
                DROP TABLE IF EXISTS field_queries;
                CREATE TABLE IF NOT EXISTS graph_checkpoints (task_id TEXT NOT NULL, paper_id TEXT NOT NULL, direction TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY(task_id,paper_id,direction));
                CREATE TABLE IF NOT EXISTS export_snapshots (task_id TEXT PRIMARY KEY, input TEXT NOT NULL, final TEXT);
                CREATE TABLE IF NOT EXISTS export_papers (task_id TEXT NOT NULL, paper_id TEXT NOT NULL, ordinal INTEGER NOT NULL, refreshed INTEGER NOT NULL DEFAULT 0, value TEXT NOT NULL, PRIMARY KEY(task_id,paper_id));
            ''')

    @contextmanager
    def connection(self):
        connection = sqlite3.connect(self.path, timeout=30)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def create_workspace(self, name='论文工作区'):
        workspace = {'id':uuid.uuid4().hex, 'name':str(name).strip()[:255] or '论文工作区', 'created':time.time(),
                     'updated':time.time(), 'papers':{}, 'importedIds':[], 'imports':[], 'activeFilter':None,
                     'prefilter':prefilter_filters({})}
        self.save_workspace(workspace)
        return workspace

    def save_workspace(self, workspace):
        with self.lock, self.connection() as connection:
            workspace['updated'] = time.time()
            header = {k:v for k,v in workspace.items() if k not in ('papers', 'cacheGeneration')}
            connection.execute('INSERT OR REPLACE INTO workspaces VALUES (?,?,?)',
                               (workspace['id'], workspace['updated'], json.dumps(header, ensure_ascii=False)))
            if 'papers' in workspace:
                connection.executemany('INSERT OR REPLACE INTO papers VALUES (?,?,?)',
                    [(workspace['id'], key, json.dumps(paper, ensure_ascii=False)) for key, paper in workspace['papers'].items()])

    def get_workspace(self, workspace_id, include_papers=True):
        with self.lock, self.connection() as connection:
            row = connection.execute('SELECT value FROM workspaces WHERE id=?', (workspace_id,)).fetchone()
        if not row:
            raise ValueError('找不到工作区。')
        workspace = json.loads(row[0])
        workspace.pop('cacheGeneration', None)
        if 'prefilter' not in workspace:
            previous = next((task['params'] for task in self.list_tasks(workspace_id)
                             if task['kind'] == 'export' and task['params'].get('paperScope') != 'imported'), {})
            workspace['prefilter'] = prefilter_filters(previous)
        for row in workspace.get('imports', []):
            if 'candidates' in row:
                row['candidates'] = [Paper.from_dict(p) for p in row['candidates']]
        if include_papers:
            with self.connection() as connection:
                workspace['papers'] = {pid:Paper.from_dict(json.loads(value)) for pid,value in connection.execute(
                    'SELECT paper_id,value FROM papers WHERE workspace_id=? ORDER BY rowid', (workspace_id,))}
        return workspace

    def mutate_workspace(self, workspace_id, edit, include_papers=False):
        with self.lock:
            workspace = self.get_workspace(workspace_id, include_papers)
            result = edit(workspace)
            self.save_workspace(workspace)
            return result

    def list_workspaces(self):
        with self.connection() as connection:
            values = [json.loads(row[0]) for row in connection.execute('SELECT value FROM workspaces ORDER BY updated DESC')]
        return [{'id':w['id'], 'name':w['name'], 'updated':w['updated'], 'imported':len(w['importedIds'])} for w in values]

    def delete_workspace(self, workspace_id):
        """Atomically remove workspace-owned data, retaining global rate limits."""
        with self.lock, self.connection() as connection:
            connection.execute('BEGIN IMMEDIATE')
            if not connection.execute('SELECT 1 FROM workspaces WHERE id=?', (workspace_id,)).fetchone():
                raise ValueError('找不到工作区。')
            tasks = [(task_id, deleted, json.loads(value)) for task_id,deleted,value in
                     connection.execute('SELECT id,deleted,value FROM tasks')]
            tasks = [(task_id, deleted, task) for task_id,deleted,task in tasks if task.get('workspaceId') == workspace_id]
            if any(not deleted and task.get('status') in ('running', 'cancelling') for _,deleted,task in tasks):
                raise ValueError('当前工作区有运行中任务，请先取消并等待任务结束后再删除。')
            for task_id,_,_ in tasks:
                for table in ('task_results', 'graph_checkpoints', 'export_snapshots', 'export_papers', 'extraction_files'):
                    connection.execute(f'DELETE FROM {table} WHERE task_id=?', (task_id,))
                connection.execute('DELETE FROM tasks WHERE id=?', (task_id,))
            connection.execute('DELETE FROM papers WHERE workspace_id=?', (workspace_id,))
            connection.execute('DELETE FROM workspaces WHERE id=?', (workspace_id,))
        return [{'id':task_id, 'kind':task.get('kind')} for task_id,_,task in tasks]

    def get_paper(self, workspace_id, paper_id):
        return self.get_papers(workspace_id, [paper_id]).get(paper_id)

    def get_papers(self, workspace_id, paper_ids):
        papers = {}
        with self.connection() as connection:
            for paper_id in paper_ids:
                row = connection.execute('SELECT value FROM papers WHERE workspace_id=? AND paper_id=?',
                                         (workspace_id, paper_id)).fetchone()
                if row:
                    papers[paper_id] = Paper.from_dict(json.loads(row[0]))
        return papers

    def save_papers(self, workspace_id, papers):
        with self.lock, self.connection() as connection:
            connection.executemany('INSERT OR REPLACE INTO papers VALUES (?,?,?)',
                                   [(workspace_id,p['paperId'],json.dumps(p, ensure_ascii=False)) for p in papers])

    def edit_paper(self, workspace_id, paper_id, edit):
        with self.lock:
            paper = self.get_paper(workspace_id, paper_id)
            if not paper:
                raise ValueError('找不到论文。')
            result = edit(paper)
            self.save_papers(workspace_id, [paper])
            return result

    def create_task(self, task, export_papers=None, *, instruction_content=None, extraction=None):
        with self.connection() as connection:
            connection.execute('INSERT INTO tasks(id,created,value) VALUES (?,?,?)',
                               (task['id'], task['created'], json.dumps(task, ensure_ascii=False)))
            if instruction_content is not None:
                connection.execute('INSERT INTO extraction_files VALUES (?,?)', (task['id'], instruction_content))
            if export_papers is not None:
                snapshot = {'formatVersion':1, 'taskId':task['id'], 'workspaceId':task['workspaceId'],
                            'createdAt':task['created'], 'params':task['params'],
                            'papers':[dict(p) for p in export_papers]}
                if extraction is not None:
                    snapshot['extraction'] = extraction
                connection.execute('INSERT INTO export_snapshots(task_id,input) VALUES (?,?)',
                                   (task['id'], json.dumps(snapshot, ensure_ascii=False)))
                connection.executemany('INSERT INTO export_papers(task_id,paper_id,ordinal,value) VALUES (?,?,?,?)',
                    [(task['id'], p['paperId'], index, json.dumps(p, ensure_ascii=False)) for index,p in enumerate(export_papers)])

    def extraction_file(self, task_id):
        with self.connection() as connection:
            row = connection.execute('SELECT content FROM extraction_files WHERE task_id=?', (task_id,)).fetchone()
        return row[0] if row else None

    def save_task(self, task):
        with self.lock, self.connection() as connection:
            connection.execute('UPDATE tasks SET value=? WHERE id=? AND deleted=0',
                               (json.dumps({k:v for k,v in task.items() if k != 'results'}, ensure_ascii=False), task['id']))

    def get_task(self, task_id, include_results=True):
        with self.lock, self.connection() as connection:
            row = connection.execute('SELECT value FROM tasks WHERE id=? AND deleted=0', (task_id,)).fetchone()
        if not row:
            raise ValueError('找不到任务或该历史已删除。')
        task = json.loads(row[0])
        if include_results:
            with self.connection() as connection:
                task['results'] = [json.loads(value) for value, in connection.execute(
                    'SELECT value FROM task_results WHERE task_id=? ORDER BY rowid', (task_id,))]
            for result in task['results']:
                if isinstance(result.get('paper'), dict):
                    result['paper'] = Paper.from_dict(result['paper'])
        return task

    def save_result(self, task_id, paper_id, result):
        with self.lock, self.connection() as connection:
            connection.execute('INSERT OR REPLACE INTO task_results SELECT ?,?,? WHERE EXISTS '
                               '(SELECT 1 FROM tasks WHERE id=? AND deleted=0)',
                               (task_id, paper_id, json.dumps(result, ensure_ascii=False), task_id))

    def extraction_replies_with_error(self, task_id):
        with self.connection() as connection:
            return [json.loads(value) for value, in connection.execute(
                'SELECT value FROM task_results WHERE task_id=? AND value LIKE ?', (task_id, '%"error":%'))]

    def list_tasks(self, workspace_id, filters_only=False):
        with self.connection() as connection:
            values = [json.loads(row[0]) for row in connection.execute('SELECT value FROM tasks WHERE deleted=0 ORDER BY created DESC')]
        return [v for v in values if v['workspaceId'] == workspace_id and (not filters_only or v['kind'] == 'filter')]

    def delete_task(self, task_id):
        with self.lock, self.connection() as connection:
            connection.execute('UPDATE tasks SET deleted=1 WHERE id=?', (task_id,))
            connection.execute('DELETE FROM extraction_files WHERE task_id=?', (task_id,))

    def interrupt_tasks(self):
        with self.lock, self.connection() as connection:
            rows = connection.execute('SELECT id,value FROM tasks WHERE deleted=0').fetchall()
            for task_id, value in rows:
                task = json.loads(value)
                if task['status'] in ('running', 'cancelling'):
                    task['status'] = 'interrupted'
                    task['progress']['finished'] = task['progress'].get('updated', task['created'])
                    connection.execute('UPDATE tasks SET value=? WHERE id=?', (json.dumps(task, ensure_ascii=False), task_id))

    def graph_checkpoint(self, task_id, paper_id, direction, rich=False):
        if not task_id:
            return None
        with self.connection() as connection:
            row = connection.execute('SELECT value FROM graph_checkpoints WHERE task_id=? AND paper_id=? AND direction=?',
                                     (task_id,paper_id,direction)).fetchone()
        value = json.loads(row[0]) if row else None
        return value if value and (not rich or value['graph'].get('metadataIncluded')) else None

    def save_graph_checkpoint(self, task_id, paper_id, direction, value):
        if task_id:
            # A page's IDs, rich node records and next cursor commit together.
            with self.lock, self.connection() as connection:
                connection.execute('INSERT OR REPLACE INTO graph_checkpoints VALUES (?,?,?,?)',
                                   (task_id,paper_id,direction,json.dumps(value, ensure_ascii=False)))

    def export_snapshot(self, task_id, final=False):
        with self.connection() as connection:
            row = connection.execute('SELECT input,final FROM export_snapshots WHERE task_id=?', (task_id,)).fetchone()
        value = row[1 if final else 0] if row else None
        return json.loads(value) if value else None

    def export_papers(self, task_id, pending_refresh=False):
        with self.connection() as connection:
            rows = connection.execute('SELECT value FROM export_papers WHERE task_id=? AND (?=0 OR refreshed=0) ORDER BY ordinal',
                                      (task_id,int(pending_refresh))).fetchall()
        return [Paper.from_dict(json.loads(value)) for value, in rows]

    def export_paper(self, task_id, paper_id):
        with self.connection() as connection:
            row = connection.execute('SELECT value FROM export_papers WHERE task_id=? AND paper_id=?', (task_id,paper_id)).fetchone()
        return Paper.from_dict(json.loads(row[0])) if row else None

    def save_export_paper(self, task_id, paper, refreshed=False):
        with self.lock, self.connection() as connection:
            connection.execute('UPDATE export_papers SET value=?,refreshed=MAX(refreshed,?) WHERE task_id=? AND paper_id=?',
                               (json.dumps(paper, ensure_ascii=False),int(refreshed),task_id,paper.paper_id))

    def finalize_export(self, task_id, snapshot):
        serialized = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(',',':'))
        snapshot = {**snapshot, 'sha256':hashlib.sha256(serialized.encode()).hexdigest()}
        with self.lock, self.connection() as connection:
            connection.execute('UPDATE export_snapshots SET final=? WHERE task_id=? AND final IS NULL',
                               (json.dumps(snapshot, ensure_ascii=False),task_id))
        return self.export_snapshot(task_id, final=True)
