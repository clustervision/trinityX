"""The sign-in chain and the [AUTH_LDAP] section of the daemon ini files the luna2 and trixd roles render.

Each template is rendered by ansible on localhost with its role's defaults, and read back with
the parser both daemons use.
"""
import glob
import json
import os
import shutil
import subprocess
from configparser import RawConfigParser

import pytest
import yaml

ROLES = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'site', 'roles', 'trinity')
# Every daemon ini of the luna2 role, so a variant added later is held to the same.
LUNA_TEMPLATES = sorted(glob.glob(os.path.join(ROLES, 'luna2', 'templates', 'luna2-daemon.ini*.j2')))
TRIXD_TEMPLATE = os.path.join(ROLES, 'trixd', 'templates', 'trixd.ini.j2')
TEMPLATES = [('luna', path) for path in LUNA_TEMPLATES] + [('trixd', TRIXD_TEMPLATE)]

# What the templates read that is neither a role default nor set by the test.
SITE = {
    'admin_group': 'admins', 'ansible_hostname': 'controller1', 'trix_ctrl_hostname': 'controller',
    'trix_domain': 'cluster', 'trix_local': '/trinity/local', 'trix_luna': '/trinity/local/luna',
    'trix_ood': '/trinity/local/ood', 'trix_etc': '/trinity/local/etc', 'trix_ssl': '/trinity/local/etc/ssl',
    'trix_images': '/trinity/images', 'trix_version': '16', 'trix_stream': 'stable', 'system_arch': 'x86_64',
    'ssl_cert_path': '/trinity/local/etc/ssl', 'ansible_fqdn': 'controller1.cluster',
    'luna_username': 'luna', 'luna_password': 'luna', 'luna_secret_key': 'secret', 'luna_protocol': 'https',
    'luna_verify_certificate': False, 'trixd_luna_delegate_password': 'delegate', 'trixd_plugins': ['core'],
}
DIRECTORY = {'uri': 'ldaps://ldap.example.com', 'base': 'ou=people,dc=example,dc=com'}
BIND_DN = 'cn=reader,dc=example,dc=com'
# Characters an ini parser might take for a comment or an interpolation.
BIND_PASSWORD = 'pa;ss #w%ord=1'


def render(tmp_path, template, variables):
    """Have ansible render the template on localhost and return the text it wrote."""
    role = template[:template.rindex(os.sep + 'templates' + os.sep)]
    task = {'name': 'Render', 'ansible.builtin.template': {'src': template, 'dest': str(tmp_path / 'rendered.ini')}}
    play = {'hosts': 'localhost', 'connection': 'local', 'gather_facts': False,
            'vars_files': [os.path.join(role, 'defaults', 'main.yml')],
            'vars': SITE, 'tasks': [task]}
    (tmp_path / 'play.yml').write_text(yaml.safe_dump([play]))
    # As extra vars: a vars file, which is how the defaults are loaded here, outranks the play's own.
    (tmp_path / 'set.json').write_text(json.dumps(variables))
    (tmp_path / 'ansible.cfg').write_text('[defaults]\n')
    env = dict(os.environ,
               ANSIBLE_STDOUT_CALLBACK='json',
               ANSIBLE_LOCAL_TEMP=str(tmp_path / 'ansible-local'),
               ANSIBLE_REMOTE_TEMP=str(tmp_path / 'ansible-remote'),
               ANSIBLE_CONFIG=str(tmp_path / 'ansible.cfg'))
    playbook = os.environ.get('ANSIBLE_PLAYBOOK') or shutil.which('ansible-playbook')
    done = subprocess.run([playbook, '-i', 'localhost,', '-e', '@' + str(tmp_path / 'set.json'), str(tmp_path / 'play.yml')],
                          env=env, cwd=str(tmp_path), capture_output=True, text=True)
    result = json.loads(done.stdout[done.stdout.index('{'):])['plays'][0]['tasks'][0]['hosts']['localhost']
    assert done.returncode == 0, result
    return (tmp_path / 'rendered.ini').read_text()


def parsed(tmp_path, template, variables):
    """The rendered ini as the daemons' parser reads it."""
    parser = RawConfigParser()
    parser.read_string(render(tmp_path, template, variables))
    return parser


def test_every_daemon_ini_is_covered():
    assert len(LUNA_TEMPLATES) >= 2 and os.path.isfile(TRIXD_TEMPLATE)


@pytest.mark.parametrize('template', LUNA_TEMPLATES, ids=os.path.basename)
def test_the_defaults_render_luna_its_chain_and_no_directory(tmp_path, template):
    ini = parsed(tmp_path, template, {})
    assert ini.get('AUTH', 'CHAIN') == 'local, pam'
    assert not ini.has_section('AUTH_LDAP')


def test_the_defaults_render_trixd_its_chain_and_no_directory(tmp_path):
    ini = parsed(tmp_path, TRIXD_TEMPLATE, {})
    assert ini.get('AUTH', 'CHAIN') == 'local, pam, peercred'
    assert not ini.has_section('AUTH_LDAP')


@pytest.mark.parametrize('template', LUNA_TEMPLATES, ids=os.path.basename)
def test_luna_renders_the_chain_it_is_given(tmp_path, template):
    ini = parsed(tmp_path, template, {'luna_auth_chain': 'local, ldap, pam'})
    assert ini.get('AUTH', 'CHAIN') == 'local, ldap, pam'


@pytest.mark.parametrize('prefix, template', TEMPLATES, ids=lambda value: os.path.basename(value))
def test_a_directory_is_rendered_key_for_key(tmp_path, prefix, template):
    directory = dict(DIRECTORY, bind_dn=BIND_DN, bind_password=BIND_PASSWORD, user_attribute='sAMAccountName')
    if prefix == 'luna':
        directory.update(id_attribute='objectGUID', group_attribute='memberOf')
    ini = parsed(tmp_path, template, {prefix + '_auth_ldap': directory})
    assert ini.has_section('AUTH_LDAP')
    assert dict(ini.items('AUTH_LDAP')) == directory


@pytest.mark.parametrize('prefix, template', TEMPLATES, ids=lambda value: os.path.basename(value))
def test_only_the_keys_that_are_set_are_rendered(tmp_path, prefix, template):
    ini = parsed(tmp_path, template, {prefix + '_auth_ldap': DIRECTORY})
    assert ini.has_section('AUTH_LDAP')
    assert dict(ini.items('AUTH_LDAP')) == DIRECTORY
