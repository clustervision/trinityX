"""No role writes an ini file that every account on the machine can read.

The ini files of Luna, AlertX and trixd hold passwords and keys.
"""
import glob
import os

import yaml

# Its package creates this one closed, and a task without a mode leaves that as it is.
CLOSED_BY_PACKAGE = {'/etc/grafana/grafana.ini'}

ROLES = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'site', 'roles')


def tasks(items):
    for task in items or []:
        if isinstance(task, dict):
            yield task
            for key in ('block', 'rescue', 'always'):
                yield from tasks(task.get(key))


def role_tasks():
    for path in glob.glob(os.path.join(ROLES, '**', 'tasks', '**', '*.y*ml'), recursive=True):
        with open(path) as handle:
            for task in tasks(yaml.safe_load(handle)):
                yield os.path.relpath(path, ROLES), task


def others_can_read(mode):
    # An unquoted 0640 reaches us as a number, a quoted one as text.
    return mode is None or bool((mode if isinstance(mode, int) else int(mode, 8)) & 0o004)


def test_every_ini_a_role_writes_is_closed_to_others():
    written, readable = 0, []
    for path, task in role_tasks():
        for module in ('template', 'ansible.builtin.template', 'copy', 'ansible.builtin.copy'):
            args = task.get(module)
            if isinstance(args, dict) and str(args.get('dest', '')).endswith('.ini'):
                written += 1
                if args['dest'] not in CLOSED_BY_PACKAGE and others_can_read(args.get('mode')):
                    readable.append(f"{path}: {args['dest']}")
    assert written, 'no ini file found: the test reads nothing'
    assert readable == []
