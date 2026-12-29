"""The portal refuses a request that another site makes to one of our apps: the ood role's ood_portal.yml.

The directives are taken from the rendered file and judged by httpd itself, on a private port.
"""
import glob
import http.client
import os
import shutil
import socket
import subprocess
import time

import pytest
import yaml

from test_auth_ldap_ini import ROLES, render

TEMPLATE = os.path.join(ROLES, 'ood', 'templates', 'ood_portal.yml.j2')
HTTPD = os.environ.get('HTTPD') or shutil.which('httpd') or shutil.which('apache2')
MODULES = (glob.glob('/usr/lib*/httpd/modules') + glob.glob('/usr/lib*/apache2/modules') + [''])[0]

pytestmark = pytest.mark.skipif(not HTTPD, reason='httpd is not installed: set HTTPD to its path')

DEEP = '/pun/sys/trinity_rack/delete_rack/r1'
ROOT = '/pun/sys/trinity_rack'
REFUSED, PASSED = 403, 204
# What an app's restart page forwards to, spelt so that only the browser reads it as another path.
FORWARDED = '/pun/sys/other/%252e%252e/trinity_rack/delete_rack/r1'
SIGN_IN = '/oidc?iss=x&target_link_uri=y'
FOREIGN_SOCKET = {'Upgrade': 'websocket', 'Origin': 'https://other.example'}
OWN_SOCKET = {'Upgrade': 'websocket', 'Origin': 'https://portal.example:8080', 'Host': 'portal.example:8080'}
# (expected, method, path, Sec-Fetch-Site, Sec-Fetch-Mode, other headers); None is a client that sends no such header.
CASES = [
    (REFUSED, 'GET', DEEP, 'cross-site', 'navigate'),
    (REFUSED, 'GET', DEEP, 'same-site', 'navigate'),
    (REFUSED, 'GET', DEEP, 'cross-site', 'no-cors'),
    (REFUSED, 'GET', DEEP, 'cross-site', 'websocket'),
    (REFUSED, 'POST', DEEP, 'cross-site', 'navigate'),
    (REFUSED, 'POST', ROOT, 'cross-site', 'navigate'),
    (REFUSED, 'GET', ROOT, 'cross-site', 'no-cors'),
    (REFUSED, 'GET', ROOT + '?message=x', 'cross-site', 'navigate'),
    (REFUSED, 'GET', ROOT + '?message=x?', 'cross-site', 'navigate'),
    (REFUSED, 'GET', '//pun//sys//trinity_rack//delete_rack/r1', 'cross-site', 'navigate'),
    (REFUSED, 'GET', '/pun/sys/%74rinity_rack/delete_rack/r1', 'cross-site', 'navigate'),
    (REFUSED, 'GET', '/pun/sys/dashboard/../trinity_rack/delete_rack/r1', 'cross-site', 'navigate'),
    (PASSED, 'GET', ROOT, 'cross-site', 'navigate'),
    (PASSED, 'GET', ROOT + '/', 'cross-site', 'navigate'),
    (PASSED, 'GET', DEEP, 'same-origin', 'cors'),
    (PASSED, 'POST', DEEP, 'same-origin', 'cors'),
    (PASSED, 'GET', DEEP, 'none', 'navigate'),
    (PASSED, 'GET', DEEP, None, None),
    (PASSED, 'POST', DEEP, None, None),
    (PASSED, 'GET', '/pun/sys/dashboard/files/fs/home', 'cross-site', 'navigate'),
    (PASSED, 'GET', '/oidc?code=x&state=y', 'cross-site', 'navigate'),
    (REFUSED, 'GET', FORWARDED, 'cross-site', 'navigate'),
    (REFUSED, 'GET', FORWARDED, 'same-site', 'navigate'),
    (REFUSED, 'POST', FORWARDED, 'cross-site', 'navigate'),
    (REFUSED, 'GET', '/pun/sys/other/.%252e/trinity_rack/delete_rack/r1', 'cross-site', 'navigate'),
    (REFUSED, 'GET', '/pun/sys/other/..%5Ctrinity_rack/delete_rack/r1', 'cross-site', 'navigate'),
    (REFUSED, 'GET', '/pun/sys/other/.%09./trinity_rack/delete_rack/r1', 'cross-site', 'navigate'),
    (REFUSED, 'GET', '/pun/sys/other/.%0A./trinity_rack/delete_rack/r1', 'cross-site', 'navigate'),
    (REFUSED, 'GET', '/pun/dev/other/%252e%252e/%252e%252e/sys/trinity_rack/delete_rack/r1', 'cross-site', 'navigate'),
    (PASSED, 'GET', FORWARDED, 'same-origin', 'navigate'),
    (PASSED, 'GET', '/pun/sys/dashboard/files/fs/home/50%25.txt', 'same-origin', 'navigate'),
    (PASSED, 'GET', '/pun/sys/dashboard/files/fs/home/50%25.txt', 'none', 'navigate'),
    (PASSED, 'GET', '/pun/sys/dashboard/files/fs/home/a%20b%C3%A9', 'cross-site', 'navigate'),
    (REFUSED, 'GET', SIGN_IN, 'cross-site', 'navigate'),
    (REFUSED, 'POST', SIGN_IN, 'cross-site', 'navigate'),
    (PASSED, 'GET', SIGN_IN, 'same-origin', 'navigate'),
    (PASSED, 'GET', SIGN_IN, None, None),
    (REFUSED, 'GET', DEEP, None, None, FOREIGN_SOCKET),
    (PASSED, 'GET', DEEP, None, None, OWN_SOCKET),
    (PASSED, 'GET', DEEP, None, None, {'Upgrade': 'websocket'}),
    (PASSED, 'GET', '/pun/sys/shell/ssh/node001', None, None, FOREIGN_SOCKET),
    # trinity_console (One-GUI) is reachable from another site at any depth, by design; a lookalike app is not.
    (PASSED, 'GET', '/pun/sys/trinity_console', 'cross-site', 'navigate'),
    (PASSED, 'GET', '/pun/sys/trinity_console/node/n1', 'cross-site', 'navigate'),
    (REFUSED, 'GET', '/pun/sys/trinity_console_evil/delete/r1', 'cross-site', 'navigate'),
    # the console is left out of the navigation block only, not the other checks.
    (REFUSED, 'GET', '/pun/sys/trinity_console/x%5Cy', 'cross-site', 'navigate'),
    (REFUSED, 'GET', '/pun/sys/trinity_console', None, None, FOREIGN_SOCKET),
]


def answers(tmp_path, directives):
    """The status a private httpd gives each case under the directives; what they let through gets 204."""
    with socket.socket() as free:
        free.bind(('127.0.0.1', 0))
        port = free.getsockname()[1]
    load = ''.join(f'<IfModule !{name}_module>\nLoadModule {name}_module {MODULES}/mod_{name}.so\n</IfModule>\n'
                   for name in ('mpm_event', 'unixd', 'authz_core', 'rewrite'))
    (tmp_path / 'httpd.conf').write_text(
        f'ServerRoot {tmp_path}\nPidFile {tmp_path}/httpd.pid\nErrorLog {tmp_path}/error.log\n'
        f'ServerName localhost\nListen 127.0.0.1:{port}\nUser #65534\nGroup #65534\n{load}'
        '<VirtualHost *>\n' + '\n'.join(directives) + '\nRewriteEngine On\nRewriteRule ^ - [R=204,L]\n</VirtualHost>\n')
    server = subprocess.Popen([HTTPD, '-f', str(tmp_path / 'httpd.conf'), '-DFOREGROUND'])
    try:
        for _ in range(50):
            if socket.socket().connect_ex(('127.0.0.1', port)) == 0:
                break
            time.sleep(0.1)
        found = []
        for _, method, path, site, mode, *other in CASES:
            connection = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
            headers = {'Sec-Fetch-Site': site, 'Sec-Fetch-Mode': mode} if site else {}
            headers.update(*other)
            connection.request(method, path, headers=headers)
            found.append(connection.getresponse().status)
            connection.close()
        return found
    finally:
        server.terminate()
        server.wait()


@pytest.mark.parametrize('provider', ['dex', 'pam'])
def test_another_site_reaches_an_app_at_its_root_only(tmp_path, provider):
    """A link, form or script on another site, or on another port of the portal's host, is refused inside an app."""
    text = render(tmp_path, TEMPLATE, {'ood_auth_provider': provider, 'ood_oidc_crypto_passphrase': 'x',
                                       'ood_enable_ssl': False, 'ood_use_ds389': False})
    # yaml keeps the last of two equal keys without a word.
    assert text.count('custom_vhost_directives:') <= 1
    directives = yaml.safe_load(text).get('custom_vhost_directives') or []
    found = answers(tmp_path, directives)
    assert [(case, status) for case, status in zip(CASES, found) if status != case[0]] == []
