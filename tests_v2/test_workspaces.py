"""Permanent workspace deletion, ownership boundaries and task exclusion."""
import os
from pathlib import Path
import sqlite3
import threading
import unittest
import uuid
from unittest.mock import patch

from paper_atlas_v2.storage import Store
from tests_v2.support import Harness, A


class WorkspaceDeletionTests(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.addCleanup(self.h.close)

    def test_deletion_removes_all_owned_rows_files_and_deleted_history_but_preserves_other_workspace(self):
        self.h.http.records[A]['authors'] = [{'authorId':'shared', 'name':'Shared Author'}]
        self.h.http.authors['shared'] = {'authorId':'shared', 'citationCount':100}
        self.h.import_ids(A)
        self.h.run('discover')
        with patch.dict(os.environ, {'OPENAI_API_KEY':'test-only'}):
            filtered = self.h.filter()
        self.assertEqual(filtered['status'], 'completed')
        exported = self.h.run('export')
        self.assertEqual(exported['status'], 'completed', exported['error'])
        target_id = self.h.id
        task_ids = [t['id'] for t in self.h.store.list_tasks(target_id)]
        self.h.store.delete_task(filtered['id'])
        self.h.store.delete_task(exported['id'])
        target_zip = self.h.service.export_path(exported['id'])
        target_part = target_zip.with_suffix('.part')
        target_part.write_bytes(b'partial export')

        self.h.id = self.h.store.create_workspace('Keep this workspace')['id']
        self.h.import_ids(A)
        other_export = self.h.run('export')
        other_zip = self.h.service.export_path(other_export['id'])
        other_bytes = other_zip.read_bytes()
        other_workspace = self.h.get()
        interval = self.h.limiter.get_interval()

        self.assertEqual(self.h.service.delete_workspace(target_id)['warnings'], [])
        self.assertFalse(target_zip.exists())
        self.assertFalse(target_part.exists())
        self.assertEqual(other_zip.read_bytes(), other_bytes)
        self.assertEqual(self.h.get(), other_workspace)
        self.assertEqual(self.h.limiter.get_interval(), interval)
        self.assertEqual([w['id'] for w in self.h.store.list_workspaces()], [self.h.id])
        with self.h.store.connection() as connection:
            self.assertEqual(connection.execute('SELECT COUNT(*) FROM papers WHERE workspace_id=?', (target_id,)).fetchone()[0], 0)
            for task_id in task_ids:
                self.assertEqual(connection.execute('SELECT COUNT(*) FROM tasks WHERE id=?', (task_id,)).fetchone()[0], 0)
                for table in ('task_results', 'graph_checkpoints', 'export_snapshots', 'export_papers'):
                    self.assertEqual(connection.execute(f'SELECT COUNT(*) FROM {table} WHERE task_id=?', (task_id,)).fetchone()[0], 0)
        with self.assertRaises(ValueError):
            Store(self.h.store.path).get_workspace(target_id)
        for task_id in task_ids:
            with self.assertRaises(ValueError):
                self.h.service.resume(task_id, background=False)

    def test_running_and_cancelling_tasks_block_only_their_own_workspace_deletion(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def hold(call):
            if call['path'] == '/paper/batch':
                entered.set()
                release.wait(5)
        self.h.http.hook = hold
        task = self.h.service.start(self.h.id, 'import', {'papers':[{'title':'Paper A', 'paperId':A}]})
        self.assertTrue(entered.wait(2))
        runtime = self.h.service.active[self.h.id]
        other_id = self.h.store.create_workspace('Other')['id']
        self.assertTrue(self.h.service.delete_workspace(other_id)['ok'])
        with self.assertRaises(ValueError):
            self.h.service.delete_workspace(self.h.id)
        self.h.service.cancel(task['id'])
        with self.assertRaises(ValueError):
            self.h.service.delete_workspace(self.h.id)
        self.assertEqual(self.h.store.get_workspace(self.h.id)['id'], self.h.id)
        release.set()
        runtime['thread'].join(5)
        self.assertFalse(runtime['thread'].is_alive())
        self.assertTrue(self.h.service.delete_workspace(self.h.id)['ok'])
        self.assertEqual(self.h.store.list_workspaces(), [])

    def test_database_running_task_is_rejected_and_interrupted_task_can_be_deleted(self):
        task = {'id':uuid.uuid4().hex, 'workspaceId':self.h.id, 'kind':'import', 'status':'running',
                'created':1, 'params':{}, 'progress':{'started':1, 'updated':1}}
        self.h.store.create_task(task)
        with self.assertRaisesRegex(ValueError, '运行中'):
            self.h.service.delete_workspace(self.h.id)
        task['status'] = 'interrupted'
        self.h.store.save_task(task)
        self.h.service.delete_workspace(self.h.id)
        self.assertEqual(self.h.store.list_workspaces(), [])
        with self.assertRaises(ValueError):
            self.h.store.get_task(task['id'])

    def test_database_failure_rolls_back_all_owned_data_and_leaves_files(self):
        self.h.import_ids(A)
        exported = self.h.run('export')
        before = self.h.get()
        task_ids = [t['id'] for t in self.h.store.list_tasks(self.h.id)]
        with self.h.store.connection() as connection:
            connection.execute("CREATE TRIGGER reject_delete BEFORE DELETE ON workspaces BEGIN SELECT RAISE(ABORT, 'test failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.h.service.delete_workspace(self.h.id)
        self.assertEqual(self.h.get(), before)
        self.assertEqual([t['id'] for t in self.h.store.list_tasks(self.h.id)], task_ids)
        self.assertIsNotNone(self.h.store.export_snapshot(exported['id'], final=True))
        self.assertTrue(self.h.service.export_path(exported['id']).exists())

    def test_unknown_workspace_does_not_change_existing_data(self):
        self.h.import_ids(A)
        before = self.h.get()
        with self.assertRaisesRegex(ValueError, '找不到工作区'):
            self.h.service.delete_workspace('missing')
        self.assertEqual(self.h.get(), before)

    def test_file_cleanup_failure_is_reported_after_committed_workspace_deletion(self):
        self.h.import_ids(A)
        exported = self.h.run('export')
        target = self.h.service.export_path(exported['id'])
        unlink = Path.unlink
        def denied(path, *args, **kwargs):
            if path == target:
                raise PermissionError('test permission failure')
            return unlink(path, *args, **kwargs)
        with patch.object(Path, 'unlink', denied):
            result = self.h.service.delete_workspace(self.h.id)
        self.assertTrue(result['ok'])
        self.assertTrue(any(str(target) in warning for warning in result['warnings']))
        self.assertEqual(self.h.store.list_workspaces(), [])
        self.assertTrue(target.exists())
