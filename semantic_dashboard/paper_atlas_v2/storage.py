"""Paper Atlas v2 workspace, paper, task, and query-cache persistence."""
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import threading
import time
import uuid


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
                CREATE TABLE IF NOT EXISTS cache (kind TEXT NOT NULL, key TEXT NOT NULL, created REAL NOT NULL, value TEXT NOT NULL, PRIMARY KEY(kind,key));
                CREATE TABLE IF NOT EXISTS cache_state (id INTEGER PRIMARY KEY, generation INTEGER NOT NULL);
                INSERT OR IGNORE INTO cache_state VALUES (1,0);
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
                     'cacheGeneration':self.cache_generation()}
        self.save_workspace(workspace)
        return workspace

    def save_workspace(self, workspace):
        with self.lock, self.connection() as connection:
            workspace['updated'] = time.time()
            header = {k:v for k,v in workspace.items() if k != 'papers'}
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
        if include_papers:
            with self.connection() as connection:
                workspace['papers'] = {pid:json.loads(value) for pid,value in connection.execute(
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

    def get_paper(self, workspace_id, paper_id):
        with self.connection() as connection:
            row = connection.execute('SELECT value FROM papers WHERE workspace_id=? AND paper_id=?', (workspace_id, paper_id)).fetchone()
        return json.loads(row[0]) if row else None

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

    def create_task(self, task):
        with self.connection() as connection:
            connection.execute('INSERT INTO tasks(id,created,value) VALUES (?,?,?)',
                               (task['id'], task['created'], json.dumps(task, ensure_ascii=False)))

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
        return task

    def save_result(self, task_id, paper_id, result):
        with self.lock, self.connection() as connection:
            connection.execute('INSERT OR REPLACE INTO task_results SELECT ?,?,? WHERE EXISTS '
                               '(SELECT 1 FROM tasks WHERE id=? AND deleted=0)',
                               (task_id, paper_id, json.dumps(result, ensure_ascii=False), task_id))

    def list_tasks(self, workspace_id, filters_only=False):
        with self.connection() as connection:
            values = [json.loads(row[0]) for row in connection.execute('SELECT value FROM tasks WHERE deleted=0 ORDER BY created DESC')]
        return [v for v in values if v['workspaceId'] == workspace_id and (not filters_only or v['kind'] == 'filter')]

    def delete_task(self, task_id):
        with self.lock, self.connection() as connection:
            connection.execute('UPDATE tasks SET deleted=1 WHERE id=?', (task_id,))

    def interrupt_tasks(self):
        with self.lock, self.connection() as connection:
            rows = connection.execute('SELECT id,value FROM tasks WHERE deleted=0').fetchall()
            for task_id, value in rows:
                task = json.loads(value)
                if task['status'] in ('running', 'cancelling'):
                    task['status'] = 'interrupted'
                    task['progress']['finished'] = task['progress'].get('updated', task['created'])
                    connection.execute('UPDATE tasks SET value=? WHERE id=?', (json.dumps(task, ensure_ascii=False), task_id))

    def cache_generation(self):
        with self.connection() as connection:
            return connection.execute('SELECT generation FROM cache_state WHERE id=1').fetchone()[0]

    def cache_get(self, kind, key, ttl=86400):
        with self.connection() as connection:
            row = connection.execute('SELECT value FROM cache WHERE kind=? AND key=? AND created>?',
                                     (kind, key, time.time()-ttl)).fetchone()
        return json.loads(row[0]) if row else None

    def cache_put(self, kind, key, value, generation):
        with self.connection() as connection:
            connection.execute('INSERT OR REPLACE INTO cache SELECT ?,?,?,? WHERE '
                               '(SELECT generation FROM cache_state WHERE id=1)=?',
                               (kind, key, time.time(), json.dumps(value, ensure_ascii=False), generation))

    def clear_cache(self):
        with self.lock, self.connection() as connection:
            count = connection.execute('SELECT COUNT(*) FROM cache').fetchone()[0]
            connection.execute('DELETE FROM cache')
            connection.execute('UPDATE cache_state SET generation=generation+1 WHERE id=1')
        return count
