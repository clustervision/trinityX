"""Every file a role copies into the sync folder sets its own mode.

The sync folder is readable by every account on the controller, and a copy without a mode
leaves its file readable by all of them; what goes there is passwords and keys.
"""
import glob
import os

import yaml

ROLES = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'site', 'roles')


def tasks(items):
    for task in items or []:
        if isinstance(task, dict):
            yield task
            for key in ('block', 'rescue', 'always'):
                yield from tasks(task.get(key))


def test_every_copy_into_sync_sets_a_mode():
    copies, modeless = 0, []
    for path in glob.glob(os.path.join(ROLES, '**', 'tasks', '*.y*ml'), recursive=True):
        with open(path) as handle:
            for task in tasks(yaml.safe_load(handle)):
                args = task.get('copy') or task.get('ansible.builtin.copy')
                if isinstance(args, dict) and 'trix_sync' in str(args.get('dest', '')):
                    copies += 1
                    if 'mode' not in args:
                        modeless.append(f"{os.path.relpath(path, ROLES)}: {task.get('name')}")
    assert copies, 'no copy into the sync folder found: the test reads nothing'
    assert modeless == []
