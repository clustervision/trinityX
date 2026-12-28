"""Every database password a role generates reaches the second controller through the sync folder.

A password generated on each controller of a pair differs between them, and after a failover the
play offers the database one it does not hold.
"""
import glob
import os

import yaml

ROLES = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'site', 'roles')
STORE = '/etc/trinity/passwords/mysql/'


def tasks(items):
    for task in items or []:
        if isinstance(task, dict):
            yield task
            for key in ('block', 'rescue', 'always'):
                yield from tasks(task.get(key))


def copies(items):
    for task in tasks(items):
        args = task.get('copy') or task.get('ansible.builtin.copy')
        if isinstance(args, dict):
            yield str(args.get('src', '')), str(args.get('dest', ''))


def test_every_generated_mysql_password_goes_through_sync():
    generated, unsynced = 0, []
    for path in glob.glob(os.path.join(ROLES, '**', 'tasks', '*.y*ml'), recursive=True):
        with open(path) as handle:
            items = yaml.safe_load(handle)
        if not any('set_fact' in task and 'lookup' in str(task['set_fact']) and STORE in str(task['set_fact'])
                   for task in tasks(items)):
            continue
        generated += 1
        from_sync = any('trix_sync' in src and STORE in dest for src, dest in copies(items))
        to_sync = any(STORE in src and 'trix_sync' in dest for src, dest in copies(items))
        if not (from_sync and to_sync):
            unsynced.append(os.path.relpath(path, ROLES))
    assert generated, 'no generated database password found: the test reads nothing'
    assert unsynced == []
