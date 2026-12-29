"""The pcs-modules role prepare.sh installs from its git source when Galaxy cannot be reached.

The script's own fallback lines are run by bash with the real ansible-galaxy, and a local git
repository stands in for the role's.
"""
import os
import shutil
import subprocess

import pytest

PREPARE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'prepare.sh')
ROLE = 'OndrejHome.pcs-modules-2'
META = 'galaxy_info: {}\n'
# Not always on the PATH: ANSIBLE_GALAXY names the one to use.
GALAXY = os.environ.get('ANSIBLE_GALAXY') or shutil.which('ansible-galaxy')

pytestmark = pytest.mark.skipif(not GALAXY or not shutil.which('git'),
                                reason='ansible-galaxy and git are needed: set ANSIBLE_GALAXY to its path')


def fallback_lines():
    """From the line that names the role file to the one that removes it."""
    with open(PREPARE) as handle:
        lines = handle.read().splitlines()
    stripped = [line.strip() for line in lines]
    start = next(number for number, line in enumerate(stripped) if line.startswith('pcs_req='))
    return lines[start:stripped.index('rm -f "$pcs_req"', start) + 1]


def test_the_fallback_installs_the_role(tmp_path):
    lines = fallback_lines()
    url = next(line.split()[-1] for line in lines if line.startswith('- src:'))
    source = tmp_path / 'source'
    (source / 'meta').mkdir(parents=True)
    (source / 'meta' / 'main.yml').write_text(META)
    (tmp_path / 'tools').mkdir()
    os.symlink(GALAXY, tmp_path / 'tools' / 'ansible-galaxy')
    (tmp_path / 'ansible.cfg').write_text('[defaults]\n')
    (tmp_path / '.gitconfig').write_text('[url "%s"]\n\tinsteadOf = %s\n' % (source, url))
    # Nothing of the machine's own ansible or git settings applies, and nothing is written outside tmp_path.
    env = dict(os.environ, HOME=str(tmp_path), TMPDIR=str(tmp_path),
               PATH=os.pathsep.join([str(tmp_path / 'tools'), os.environ['PATH']]),
               ANSIBLE_CONFIG=str(tmp_path / 'ansible.cfg'),
               ANSIBLE_LOCAL_TEMP=str(tmp_path / 'ansible-local'),
               ANSIBLE_ROLES_PATH=str(tmp_path / 'roles'),
               GIT_CONFIG_GLOBAL=str(tmp_path / '.gitconfig'), GIT_CONFIG_NOSYSTEM='1')
    git = ['git', '-C', str(source), '-c', 'user.name=test', '-c', 'user.email=test@localhost']
    for arguments in (['init', '-q'], ['add', '.'], ['commit', '-q', '-m', 'role']):
        subprocess.run(git + arguments, env=env, check=True)
    done = subprocess.run(['bash', '-c', '\n'.join(lines)], env=env, cwd=str(tmp_path),
                          capture_output=True, text=True)
    installed = tmp_path / 'roles' / ROLE / 'meta' / 'main.yml'
    assert installed.is_file() and installed.read_text() == META, done.stdout + done.stderr
