"""The private key of the cluster's certificate authority is readable by its owner only.

It shares a directory with the certificate keys, which the group of the TLS services may read.
The ssl-cert role runs here for a pair of controllers in a scratch folder. An openssl in front of
the real one notes the key's mode at every call, so a key that is open halfway a run shows too.
"""
import getpass
import grp
import os
import re
import shutil
import stat
import subprocess

import pytest
import yaml

ROLES = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'site', 'roles', 'trinity')


def mode(path):
    return oct(stat.S_IMODE(os.stat(path).st_mode))


class Controller:
    """One controller: its own certificate folder, and the sync folder it shares with the other."""

    def __init__(self, root, name):
        self.root, self.name = root, name
        self.ssl, self.sync, self.seen = root / name / 'ssl', root / 'sync', root / f'{name}.modes'
        self.key, self.crt, self.host_key = (self.ssl / f for f in ('cluster-ca.key', 'cluster-ca.crt', f'{name}.key'))

    def run(self):
        """Run the role and return the number of changed tasks."""
        group = grp.getgrgid(os.getgid()).gr_name
        play = {'hosts': 'localhost', 'connection': 'local', 'gather_facts': True, 'roles': [os.path.join(ROLES, 'ssl-cert')]}
        site = {'ansible_fqdn': self.name, 'primary': self.name == 'primary', 'ha': True, 'on_controller': True,
                'in_image': False, 'trix_ctrl_hostname': 'floating', 'trix_sync': str(self.sync),
                'ssl_cert_path': str(self.ssl), 'ssl_ca_cert': str(self.crt), 'ssl_ca_key': str(self.key),
                'ssl_cert_altname': [self.name], 'ssl_cert_altip': ['127.0.0.1'],
                'ssl_cert_owner': getpass.getuser(), 'ssl_cert_owner_id': os.getuid(),
                'ssl_cert_group': group, 'ssl_cert_group_id': os.getgid(),
                'ssl_ca_cert_store': [{'name': "{{ ansible_facts['os_family'] }}", 'location': str(self.root / self.name),
                                       'update_trust': 'true'}]}
        (self.root / 'play.yml').write_text(yaml.safe_dump([play]))
        (self.root / 'site.yml').write_text(yaml.safe_dump(site))
        (self.root / 'ansible.cfg').write_text('[defaults]\n')
        wrapper = self.root / 'bin' / 'openssl'
        wrapper.parent.mkdir(exist_ok=True)
        wrapper.write_text(f'#!/bin/sh\n[ ! -e {self.key} ] || stat -c %a {self.key} >> {self.seen}\n'
                           f'exec {shutil.which("openssl")} "$@"\n')
        wrapper.chmod(0o755)
        env = dict(os.environ, PATH=f"{wrapper.parent}:{os.environ['PATH']}", ANSIBLE_CONFIG=str(self.root / 'ansible.cfg'),
                   ANSIBLE_LOCAL_TEMP=str(self.root / 'local'), ANSIBLE_REMOTE_TEMP=str(self.root / 'remote'))
        playbook = os.environ.get('ANSIBLE_PLAYBOOK') or shutil.which('ansible-playbook')
        done = subprocess.run([playbook, '-i', 'localhost,', '-e', f"@{self.root / 'site.yml'}", str(self.root / 'play.yml')],
                              env=env, cwd=str(self.root), capture_output=True, text=True, umask=0o022)
        assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-1000:]
        return int(re.search(r'changed=(\d+)', done.stdout).group(1))


@pytest.fixture(scope='module')
def pair(tmp_path_factory):
    root = tmp_path_factory.mktemp('pair')
    controllers = [Controller(root, name) for name in ('primary', 'secondary')]
    for controller in controllers:
        controller.ssl.mkdir(parents=True)  # the trix-tree role makes it, earlier in the play
        controller.run()
    return controllers


def test_the_authority_key_is_owner_only_on_both_controllers(pair):
    assert [mode(c.key) for c in pair] == ['0o600', '0o600']


def test_the_sync_copy_is_closed_to_everyone_else(pair):
    assert mode(pair[0].sync / 'ssl') == '0o700'
    assert mode(pair[0].sync / 'ssl' / 'cluster-ca.key') == '0o600'


def test_the_authority_key_is_never_open_during_a_run(pair):
    seen = {c.name: c.seen.read_text().split() for c in pair}
    assert all(seen.values()), 'openssl was not called with the key in place: the test reads nothing'
    assert {name: set(modes) for name, modes in seen.items()} == {'primary': {'600'}, 'secondary': {'600'}}


def test_the_services_keep_their_own_key_and_the_certificates(pair):
    for controller in pair:
        assert mode(controller.host_key) == '0o640'
        assert mode(controller.crt) == '0o644'
        subprocess.run(['openssl', 'verify', '-CAfile', str(pair[0].crt), str(controller.ssl / f'{controller.name}.crt')], check=True)


def test_a_normal_run_tightens_an_existing_cluster_once(pair):
    for controller in pair:
        controller.key.chmod(0o640)
        controller.run()
        assert mode(controller.key) == '0o600'
        assert controller.run() == 0
