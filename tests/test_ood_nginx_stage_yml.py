"""The environment the ood role gives the per-user nginx in nginx_stage.yml, per distribution and brand."""
import os

import yaml

from test_auth_ldap_ini import ROLES, render

TEMPLATE = os.path.join(ROLES, 'ood', 'templates', 'branding', 'TrinityX', 'nginx_stage.yml.j2')


def rendered(tmp_path, family, release, brand):
    """The rendered file as text and as yaml reads it, for the distribution family, major release and brand."""
    directory = tmp_path / (family + release + brand)
    directory.mkdir()
    text = render(directory, TEMPLATE, {'ansible_os_family': family, 'ansible_distribution_major_version': release,
                                        'ood_brand': brand})
    return text, yaml.safe_load(text)


def test_node_runs_without_its_jit_on_el10_only(tmp_path):
    """httpd denies writable and executable memory from EL 10 on; an Ubuntu release number is higher still."""
    for brand in ('TrinityX', 'Other'):
        for family, release, options in (('RedHat', '10', '--jitless'), ('RedHat', '9', None), ('Debian', '24', None)):
            text, config = rendered(tmp_path, family, release, brand)
            environment = config.get('pun_custom_env', {})
            assert environment.get('NODE_OPTIONS') == options, (family, release, brand)
            # yaml keeps the last of two equal keys without a word, and reads an empty one as None.
            assert text.count('pun_custom_env:') == (1 if environment else 0)
            assert ('OOD_DASHBOARD_TITLE' in environment) == (brand == 'TrinityX')
            assert config['proxy_user'] == 'apache'
