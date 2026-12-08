"""The kernel the luna/osimage-create role records for an image that holds more than one.

The task's own shell line is run by ansible on localhost against a made-up image tree.
"""
import json
import os
import shutil
import subprocess

import pytest
import yaml

ROLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'site', 'roles', 'luna', 'osimage-create')
PICK_TASK = 'Kernel version in image'


def pick_task():
    with open(os.path.join(ROLE, 'tasks', 'main.yml')) as handle:
        for task in yaml.safe_load(handle):
            if task.get('name') == PICK_TASK:
                return task
    raise AssertionError('no task named %r in main.yml' % PICK_TASK)


def make_tree(tmp_path, kernels, modules_dep=True):
    """An image tree with one lib/modules directory per kernel, as an installed kernel leaves it."""
    tree = tmp_path / 'image'
    for kernel in kernels:
        (tree / 'lib' / 'modules' / kernel).mkdir(parents=True)
        if modules_dep:
            (tree / 'lib' / 'modules' / kernel / 'modules.dep').write_text('')
    assert sorted(os.listdir(tree / 'lib' / 'modules')) == sorted(kernels)
    return tree


def picked(tmp_path, tree):
    """Run the role's task on localhost and return what it registers as the kernel version."""
    play = {'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
            'vars': {'luna_image_path': str(tree)}, 'tasks': [pick_task()]}
    (tmp_path / 'play.yml').write_text(yaml.safe_dump([play]))
    (tmp_path / 'ansible.cfg').write_text('[defaults]\n')
    env = dict(os.environ,
               ANSIBLE_STDOUT_CALLBACK='json',
               ANSIBLE_LOCAL_TEMP=str(tmp_path / 'ansible-local'),
               ANSIBLE_REMOTE_TEMP=str(tmp_path / 'ansible-remote'),
               ANSIBLE_CONFIG=str(tmp_path / 'ansible.cfg'))
    playbook = os.environ.get('ANSIBLE_PLAYBOOK') or shutil.which('ansible-playbook')
    done = subprocess.run([playbook, '-i', 'localhost,', str(tmp_path / 'play.yml')],
                          env=env, cwd=str(tmp_path), capture_output=True, text=True)
    report = json.loads(done.stdout[done.stdout.index('{'):])
    result = report['plays'][0]['tasks'][0]['hosts']['localhost']
    assert done.returncode == 0 and result['rc'] == 0, result
    return result['stdout']


def test_the_only_kernel_is_picked(tmp_path):
    tree = make_tree(tmp_path, ['5.14.0-570.el9.x86_64'])
    assert picked(tmp_path, tree) == '5.14.0-570.el9.x86_64'


def test_a_debug_kernel_is_never_picked(tmp_path):
    tree = make_tree(tmp_path, ['5.14.0-427.el9.x86_64', '5.14.0-570.el9.x86_64+debug'])
    assert picked(tmp_path, tree) == '5.14.0-427.el9.x86_64'


def test_the_newer_of_two_kernels_with_as_many_digits_is_picked(tmp_path):
    tree = make_tree(tmp_path, ['5.14.0-427.el9.x86_64', '5.14.0-570.el9.x86_64'])
    assert picked(tmp_path, tree) == '5.14.0-570.el9.x86_64'


@pytest.mark.parametrize('older, newer', [
    ('5.14.0-62.el9', '5.14.0-570.el9'),
    ('5.14.0-70.13.1.el9_0.x86_64', '5.14.0-570.12.1.el9_6.x86_64'),
    ('4.18.0-80.el8.x86_64', '4.18.0-553.el8_10.x86_64'),
    ('6.8.0-9-generic', '6.8.0-10-generic'),
])
def test_the_newer_kernel_is_picked_when_its_number_has_more_digits(tmp_path, older, newer):
    """A release number is a number: 570 is newer than 62 although it sorts before it as text."""
    tree = make_tree(tmp_path, [older, newer])
    assert picked(tmp_path, tree) == newer


def test_the_newer_kernel_is_picked_from_the_directory_names_alone(tmp_path):
    """With no modules.dep in the tree the task falls back to the directory names."""
    tree = make_tree(tmp_path, ['5.14.0-62.el9', '5.14.0-570.el9'], modules_dep=False)
    assert picked(tmp_path, tree) == '5.14.0-570.el9'
