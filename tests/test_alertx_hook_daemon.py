"""The daemon a node's AlertX hook signs in at and sends its hardware rules to: the alertx role's alertx-hook.sh.j2.

The rendered hook is run by bash against a stand-in for trixd and one for Luna, with both ini
paths inside the test's folder; the tools a node has and the pause between two tries are stand-ins.
"""
import http.server
import json
import os
import shutil
import socket
import subprocess
import threading

import pytest

from test_auth_ldap_ini import ROLES, render

TEMPLATE = os.path.join(ROLES, 'alertx', 'templates', 'alertx-hook.sh.j2')
TPM = '0xABC'
# name: commands
TOOLS = {
    'hostname': '[ "$1" == "--long" ] && echo node001.cluster || echo node001',
    'ldconfig': 'exit 0',
    'tpm2_pcrread': 'echo "  sha256:"; echo "    0 : %s"' % TPM,
    # A node without a TPM key to prove.
    'luna-tpm-proof': 'exit 1',
    # No pause, and one line for each time the hook waited.
    'sleep': 'echo "$1" >> "$(dirname "$0")/../slept"',
}
TRIXD_ACCOUNT, LUNA_ACCOUNT = ('trixd-node', 'trixd=pass'), ('luna-node', 'luna=pass')
TRIES = 10


class Daemon(http.server.BaseHTTPRequestHandler):
    """Hands out its token for its account, takes the rules with that token, and keeps each request."""

    def answer(self):
        body = self.rfile.read(int(self.headers.get('Content-Length', 0))).decode()
        server = self.server
        server.asked.append((self.command, self.path, body, self.headers.get('x-access-tokens')))
        status, reply = 401, '{"message":"refused"}'
        if not server.refuses and (self.command, self.path) == server.signin:
            sent = json.loads(body)
            if (sent.get('username'), sent.get('password')) == server.account:
                status, reply = 200, server.token_answer
        elif not server.refuses and (self.command, self.path) == server.rules \
                and self.headers.get('x-access-tokens') == server.token:
            status, reply = 200, '[{"status": true}]'
        self.send_response(status)
        self.send_header('Content-Length', str(len(reply)))
        self.end_headers()
        self.wfile.write(reply.encode())

    do_POST = do_PATCH = do_GET = answer

    def log_message(self, *args):
        pass


def daemon(account, token, token_answer, signin, rules):
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Daemon)
    server.account, server.token, server.token_answer = account, token, token_answer % token
    server.signin, server.rules, server.asked, server.refuses = signin, rules, [], False
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture
def daemons():
    """A trixd and a Luna, each with the address, account and token answer of the real one."""
    trixd = daemon(TRIXD_ACCOUNT, 'trixd-token', '{"token":"%s"}',
                   ('POST', '/api/v1/auth/node/node001'), ('PATCH', '/api/v1/prometheus/hw-rules/node001'))
    luna = daemon(LUNA_ACCOUNT, 'luna-token', '{"token": "%s"}',
                  ('POST', '/tpm/node001'), ('POST', '/import/prometheus_hw_rules'))
    yield trixd, luna
    for server in (trixd, luna):
        server.shutdown()
        server.server_close()


def closed_port():
    with socket.socket() as free:
        free.bind(('127.0.0.1', 0))
        return free.getsockname()[1]


def ini(account, port):
    return '[API]\nUSERNAME = %s\nPASSWORD = %s\nENDPOINT = 127.0.0.1:%d\nPROTOCOL = http\n' % (account + (port,))


def run_hook(tmp_path, trixd, luna_port, trixd_ini=None):
    """Run the rendered hook as a node would; returns the process, the trixd.ini path and how often it waited."""
    luna_ini = tmp_path / 'luna' / 'node' / 'config' / 'luna.ini'
    trixd_path = tmp_path / 'local' / 'trixd' / 'node' / 'config' / 'trixd.ini'
    for path, text in ((luna_ini, ini(LUNA_ACCOUNT, luna_port)), (trixd_path, trixd_ini)):
        path.parent.mkdir(parents=True)
        if text is not None:
            path.write_text(text)
    tools = tmp_path / 'tools'
    tools.mkdir()
    for name, commands in TOOLS.items():
        (tools / name).write_text('#!/bin/bash\n%s\n' % commands)
        (tools / name).chmod(0o755)
    hook = render(tmp_path, TEMPLATE, {'trix_luna': str(tmp_path / 'luna'), 'trix_local': str(tmp_path / 'local'),
                                       'trix_ctrl_ip': '127.0.0.1', 'luna_protocol': 'http'})
    (tmp_path / 'alertx-hook.sh').write_text(hook)
    # TRIXD_PORT is where a hook that sent Luna's node on to trixd would find the stand-in.
    env = dict(os.environ, PATH=str(tools) + os.pathsep + os.environ['PATH'], TRIXD_PORT=str(trixd.server_address[1]))
    done = subprocess.run([shutil.which('bash'), str(tmp_path / 'alertx-hook.sh')], env=env, cwd=str(tmp_path),
                          capture_output=True, text=True, timeout=50)
    slept = tmp_path / 'slept'
    return done, trixd_path, len(slept.read_text().splitlines()) if slept.exists() else 0


def signin_body(account):
    return '{"tpm_sha256":"%s","username":"%s","password":"%s"}' % ((TPM,) + account)


def chosen(done):
    return [line for line in done.stdout.splitlines() if line.startswith('Using ')]


def test_with_a_trixd_ini_the_node_signs_in_at_trixd_and_sends_its_rules_there(tmp_path, daemons):
    trixd, luna = daemons
    port = trixd.server_address[1]
    done, trixd_ini, slept = run_hook(tmp_path, trixd, luna.server_address[1], ini(TRIXD_ACCOUNT, port))
    assert luna.asked == []
    assert trixd.asked == [
        ('POST', '/api/v1/auth/node/node001', signin_body(TRIXD_ACCOUNT), None),
        ('PATCH', '/api/v1/prometheus/hw-rules/node001', '{"force": false}', 'trixd-token')]
    assert (done.returncode, slept) == (0, 0), done.stdout + done.stderr
    assert chosen(done) == ['Using trixd at http://127.0.0.1:%d: %s is there' % (port, trixd_ini)]


def test_without_a_trixd_ini_the_node_signs_in_at_luna_and_sends_its_rules_there(tmp_path, daemons):
    """As before trixd: the long host name in the body, which Luna holds against the node of the token."""
    trixd, luna = daemons
    port = luna.server_address[1]
    done, trixd_ini, slept = run_hook(tmp_path, trixd, port)
    assert trixd.asked == []
    assert luna.asked == [
        ('POST', '/tpm/node001', signin_body(LUNA_ACCOUNT), None),
        ('POST', '/import/prometheus_hw_rules', '[{ "hostname": "node001.cluster", "force": false}]', 'luna-token')]
    assert (done.returncode, slept) == (0, 0), done.stdout + done.stderr
    assert chosen(done) == ['Using Luna at http://127.0.0.1:%d: no %s' % (port, trixd_ini)]


@pytest.mark.parametrize('state', ['refuses', 'down'])
def test_luna_is_never_asked_when_trixd_fails(tmp_path, daemons, state):
    trixd, luna = daemons
    trixd.refuses = True
    port = trixd.server_address[1] if state == 'refuses' else closed_port()
    done, trixd_ini, slept = run_hook(tmp_path, trixd, luna.server_address[1], ini(TRIXD_ACCOUNT, port))
    assert luna.asked == []
    # Every try reached trixd, or nothing did.
    assert len(trixd.asked) == (2 * TRIES if state == 'refuses' else 0)
    assert (done.returncode, slept) == (2, TRIES - 1), done.stdout + done.stderr
    assert chosen(done) == ['Using trixd at http://127.0.0.1:%d: %s is there' % (port, trixd_ini)]


@pytest.mark.parametrize('state', ['refuses', 'down'])
def test_trixd_is_never_asked_when_luna_fails(tmp_path, daemons, state):
    trixd, luna = daemons
    luna.refuses = True
    port = luna.server_address[1] if state == 'refuses' else closed_port()
    done, trixd_ini, slept = run_hook(tmp_path, trixd, port)
    assert trixd.asked == []
    assert len(luna.asked) == (2 * TRIES if state == 'refuses' else 0)
    assert (done.returncode, slept) == (2, TRIES - 1), done.stdout + done.stderr
    assert chosen(done) == ['Using Luna at http://127.0.0.1:%d: no %s' % (port, trixd_ini)]


@pytest.mark.parametrize('text', ['', '[API]\nUSERNAME = %s\nPASSWORD = %s\n' % TRIXD_ACCOUNT],
                         ids=['empty', 'no address'])
def test_a_trixd_ini_without_an_address_stops_the_hook_and_luna_is_never_asked(tmp_path, daemons, text):
    """The file is the choice for trixd, whatever is in it: the hook says what is missing and stops."""
    trixd, luna = daemons
    done, trixd_ini, slept = run_hook(tmp_path, trixd, luna.server_address[1], text)
    assert luna.asked == [] and trixd.asked == []
    assert (done.returncode, slept) == (1, 0), done.stdout + done.stderr
    assert str(trixd_ini) in done.stderr and 'ENDPOINT' in done.stderr


def test_a_trixd_ini_without_an_account_is_refused_by_trixd_and_luna_is_never_asked(tmp_path, daemons):
    trixd, luna = daemons
    port = trixd.server_address[1]
    done, _, slept = run_hook(tmp_path, trixd, luna.server_address[1], '[API]\nENDPOINT = 127.0.0.1:%d\nPROTOCOL = http\n' % port)
    assert luna.asked == []
    assert len(trixd.asked) == 2 * TRIES
    assert (done.returncode, slept) == (2, TRIES - 1), done.stdout + done.stderr


def test_the_line_that_names_the_choice_holds_no_account_or_token(tmp_path, daemons):
    trixd, luna = daemons
    done, _, _ = run_hook(tmp_path, trixd, luna.server_address[1], ini(TRIXD_ACCOUNT, trixd.server_address[1]))
    assert len(chosen(done)) == 1
    assert [word for word in TRIXD_ACCOUNT + LUNA_ACCOUNT + ('trixd-token', TPM) if word in chosen(done)[0]] == []
