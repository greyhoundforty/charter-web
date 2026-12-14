"""Test doubles shared by several test modules."""
from errors import TrackerUnavailable


class FakeTracker:
    def __init__(self):
        self.issues = []
        self.calls = []
        self.fail = False

    def _check(self, name):
        self.calls.append(name)
        if self.fail:
            raise TrackerUnavailable('down')

    def init(self, project):
        self._check('init')

    def list_all(self, project):
        self._check('list_all')
        return list(self.issues)

    def create(self, project, title, priority, due=None):
        self._check('create')
        issue = dict(id=f'task-{len(self.issues) + 1}', title=title, priority=int(priority), status='open',
                     created_at='2026-01-01')
        if due:
            issue['due_at'] = f'{due}T12:00:00Z'
        self.issues.append(issue)
        return issue

    def import_issues(self, project, rows):
        self._check('import_issues')
        for row in rows:
            self.issues.append(dict(row, id=f'task-{len(self.issues) + 1}'))

    def set_due(self, project, issue_id, due):
        self._check('set_due')
        issue = next(i for i in self.issues if i['id'] == issue_id)
        issue.pop('due_at', None)
        if due:
            issue['due_at'] = f'{due}T12:00:00Z'
        return [dict(issue)]

    def close(self, project, issue_id):
        self._check('close')
        issue = next(i for i in self.issues if i['id'] == issue_id)
        issue['status'] = 'closed'
        return [issue]
