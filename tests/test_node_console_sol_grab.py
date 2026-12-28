"""The node-console role configures and starts sol-grab; the program is luna2-utils'.

A copy of the program in the role and one in luna2-utils would drift apart, and the unit
would go on starting the older one.
"""
import os

import jinja2
import yaml

ROLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'site', 'roles', 'trinity',
                    'node-console')
VALUES = {'trix_local': '/trinity/local',
          'node_console_sol_grab_base_dir': '/trinity/local/console/sol-grab',
          'node_console_sol_grab_daemon_dir': '/trinity/local/console/sol-grab/daemon',
          'node_console_sol_grab_ini_dir': '/trinity/local/console/sol-grab/config'}


def tasks():
    with open(os.path.join(ROLE, 'tasks', 'main.yml')) as handle:
        return [task for item in yaml.safe_load(handle) for task in item.get('block', [item])]


def unit():
    with open(os.path.join(ROLE, 'templates', 'sol-grab.service.j2')) as handle:
        return jinja2.Template(handle.read()).render(VALUES).splitlines()


def test_the_role_renders_no_program_of_its_own():
    rendered = sorted(task['template']['src'] for task in tasks() if 'template' in task)
    assert rendered == ['sol-grab.ini.j2', 'sol-grab.service.j2']
    assert sorted(os.listdir(os.path.join(ROLE, 'templates'))) == rendered


def test_the_unit_starts_sol_grab_of_luna2_utils_and_names_the_ini_the_role_writes():
    lines = unit()
    assert 'ExecStart=/trinity/local/python/bin/sol-grab' in lines
    assert 'Environment=SOL_GRAB_INI=/trinity/local/console/sol-grab/config/sol-grab.ini' in lines
    written = next(task['template']['dest'] for task in tasks()
                   if task.get('template', {}).get('src') == 'sol-grab.ini.j2')
    assert written == '{{ node_console_sol_grab_ini_dir }}/sol-grab.ini'
    assert not any('/daemon' in line for line in lines)


def test_the_program_of_before_luna2_utils_carried_it_is_removed():
    removed = [task for task in tasks() if task.get('file', {}).get('state') == 'absent']
    assert [task['file']['path'] for task in removed] == ['{{ node_console_sol_grab_daemon_dir }}']
    assert removed[0]['notify'] == 'restart sol-grab'


def test_a_run_restarts_sol_grab_so_that_a_newer_luna2_utils_is_the_one_running():
    service = next(task['systemd'] for task in tasks() if task.get('name') == 'Manage the sol-grab service')
    state = jinja2.Template(service['state'])
    assert state.render(node_console_sol_grab_enable=True) == 'restarted'
    assert state.render(node_console_sol_grab_enable=False) == 'stopped'
