"""The Luna web server hands out a file under /files/ only, and only after the daemon agreed: the luna2 role's nginx-luna2.conf.j2.

The rendered file is read as text, and where nginx is installed it is judged by nginx itself, on a
private port, with a stand-in for the daemon.
"""
import http.client
import http.server
import os
import shutil
import socket
import subprocess
import threading
import time

import pytest

from test_auth_ldap_ini import ROLES, render

TEMPLATE = os.path.join(ROLES, 'luna2', 'templates', 'nginx-luna2.conf.j2')
NGINX = os.environ.get('NGINX') or shutil.which('nginx', path=os.environ.get('PATH', '') + os.pathsep + '/usr/sbin')

IMAGE, KERNEL, TOKEN = 'compute.tar.bz2', 'compute-vmlinuz', 'good'
# What the stand-in lets through without a token, by the address as the client wrote it.
OPEN = {'/files/' + KERNEL}
REFUSED, MISSING = (401, ''), (404, '')
# (expected status and body, path, token)
CASES = [
    (MISSING, '/' + IMAGE, None),
    (MISSING, '/' + IMAGE, TOKEN),
    (MISSING, '/boot/../' + IMAGE, None),
    (MISSING, '/boot/..%2f' + IMAGE, None),
    (MISSING, '/', None),
    (REFUSED, '/files/' + IMAGE, None),
    ((200, IMAGE), '/files/' + IMAGE, TOKEN),
    ((200, IMAGE), '/files/' + IMAGE + '?x=1', TOKEN),
    ((200, KERNEL), '/files/' + KERNEL, None),
    # The same file under another spelling is still the daemon's to judge.
    (REFUSED, '/files/./' + KERNEL, None),
    ((200, 'daemon /boot'), '/boot', None),
    ((200, 'daemon /boot/search/mac/aa'), '/boot/search/mac/aa', None),
    # What the daemon's failed-boot script chains to.
    ((200, 'daemon /boot/disk'), '//boot/disk', None),
]


class Daemon(http.server.BaseHTTPRequestHandler):
    """Answers /filesauth as the daemon would, and names the path of anything else it is sent."""
    asked = []

    def do_GET(self):
        body = b''
        if self.path == '/filesauth':
            address = self.headers.get('X-Original-URI')
            self.asked.append((address, self.headers.get('CallType')))
            self.send_response(200 if address in OPEN or self.headers.get('x-access-tokens') == TOKEN else 401)
        else:
            body = ('daemon ' + self.path).encode()
            self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def layout(text):
    """The server's own directives, and those of each location by its address."""
    own, locations, inside, depth = [], {}, None, 0
    for line in (line.strip() for line in text.splitlines()):
        if not line or line.startswith('#'):
            continue
        if depth == 1 and line.startswith('location '):
            inside = locations.setdefault(line[len('location '):].rstrip('{').strip(), [])
        elif depth == 1:
            own.append(line)
        elif depth > 1:
            inside.append(line)
        depth += line.count('{') - line.count('}')
    return own, locations


def answers(tmp_path, text, daemon_port):
    """The status and body a private nginx gives each case under the rendered server."""
    with socket.socket() as free:
        free.bind(('127.0.0.1', 0))
        port = free.getsockname()[1]
    # Only where it listens and where the daemon is; each must be there to be moved.
    for old, new in (('listen 7051;', f'listen 127.0.0.1:{port};'), ('listen [::]:7051;', ''),
                     ('://127.0.0.1:7050/', f'://127.0.0.1:{daemon_port}/')):
        assert old in text, old
        text = text.replace(old, new)
    (tmp_path / 'luna.conf').write_text(text)
    temporary = ''.join(f'{name}_temp_path {tmp_path}/{name};\n'
                        for name in ('client_body', 'proxy', 'fastcgi', 'uwsgi', 'scgi'))
    # A worker of root's nginx is another user, who cannot read the test's folder.
    user = 'user root;\n' if os.geteuid() == 0 else ''
    (tmp_path / 'nginx.conf').write_text(
        f'{user}daemon off;\npid {tmp_path}/nginx.pid;\nerror_log {tmp_path}/error.log;\nevents {{}}\n'
        f'http {{\naccess_log off;\n{temporary}include {tmp_path}/luna.conf;\n}}\n')
    server = subprocess.Popen([NGINX, '-p', str(tmp_path), '-c', str(tmp_path / 'nginx.conf')], stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            if socket.socket().connect_ex(('127.0.0.1', port)) == 0:
                break
            time.sleep(0.1)
        assert server.poll() is None, (tmp_path / 'error.log').read_text()
        found = []
        for _, path, token in CASES:
            connection = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
            connection.request('GET', path, headers={'x-access-tokens': token} if token else {})
            response = connection.getresponse()
            body = response.read().decode()
            found.append((response.status, body if response.status == 200 else ''))
            connection.close()
        return found
    finally:
        server.terminate()
        server.wait()


@pytest.mark.parametrize('protocol', ['http', 'https'])
def test_only_files_reads_from_disk_and_asks_the_daemon_first(tmp_path, protocol):
    own, locations = layout(render(tmp_path, TEMPLATE, {'luna_protocol': protocol}))

    def disk(lines):
        return [line for line in lines if line.split()[0] in ('root', 'alias')]
    # A root of the server's own is what any location without one would serve from.
    assert disk(own) == []
    assert [address for address, lines in locations.items() if disk(lines)] == ['/files/']
    assert 'auth_request /filesauth;' in locations['/files/']
    assert locations['/'][0] == 'return 404;'
    # Whatever does not read from disk goes to the daemon or answers by itself.
    assert [address for address, lines in locations.items()
            if address != '/files/' and not any(line.startswith(('proxy_pass ', 'return ')) for line in lines)] == []
    for address in ('= /filesauth', '/boot'):
        assert f'proxy_pass {protocol}://127.0.0.1:7050{address.split()[-1]};' in locations[address]


@pytest.mark.skipif(not NGINX, reason='nginx is not installed: set NGINX to its path')
def test_nginx_hands_out_a_file_under_files_only_and_after_the_daemon_agreed(tmp_path):
    """An image asked for outside /files/, also by way of /boot/.., is not there; /boot still reaches the daemon."""
    files = tmp_path / 'luna' / 'files'
    files.mkdir(parents=True)
    for name in (IMAGE, KERNEL):
        (files / name).write_text(name)
    daemon = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Daemon)
    threading.Thread(target=daemon.serve_forever, daemon=True).start()
    Daemon.asked.clear()
    try:
        text = render(tmp_path, TEMPLATE, {'luna_protocol': 'http', 'trix_luna': str(tmp_path / 'luna')})
        found = answers(tmp_path, text, daemon.server_address[1])
    finally:
        daemon.shutdown()
        daemon.server_close()
    assert [(case, answer) for case, answer in zip(CASES, found) if answer != case[0]] == []
    # The daemon was asked once for each address under /files/, as the client wrote it.
    assert Daemon.asked == [(path, 'MAJOR') for _, path, _ in CASES if path.startswith('/files/')]
