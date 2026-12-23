"""The memory and swap alerts of the generic rules file the prometheus-server role renders.

The template is rendered by ansible on localhost, and promtool evaluates its alerts on made-up
series, as its rule tests do.
"""
import os
import shutil
import subprocess

import pytest
import yaml

from test_auth_ldap_ini import ROLES, render

TEMPLATE = os.path.join(ROLES, 'prometheus-server', 'templates', 'generic.rules.j2')
# Not on the PATH of a controller: PROMTOOL names the one the role installed.
PROMTOOL = os.environ.get('PROMTOOL') or shutil.which('promtool')
ALERT_JOBS = {'HighMemoryUsage75PercentOnController': 'luna_controllers',
              'HighMemoryUsage95PercentOnController': 'luna_controllers',
              'SwappingOnController': 'luna_controllers', 'SwappingOnNodes': 'luna_nodes'}
GB = 2 ** 30

pytestmark = pytest.mark.skipif(not PROMTOOL, reason='promtool is not installed: set PROMTOOL to its path')


def host(instance, job='luna_controllers', **gigabytes):
    """The series of one host, constant over time: /proc/meminfo fields and ZFS ARC statistics by name."""
    return [{'series': '%s{job="%s", instance="%s"}' % (
                 ('node_zfs_%s' if name.startswith('arc_') else 'node_memory_%s_bytes') % name, job, instance),
             'values': '%dx120' % (value * GB)}
            for name, value in gigabytes.items()]


def check(tmp_path, series, firing):
    """Have promtool compare what fires after two hours with `firing`: the instances per alert."""
    (tmp_path / 'generic.rules').write_text(render(tmp_path, TEMPLATE, {}))
    rules = {rule['alert']: rule
             for rule in yaml.safe_load((tmp_path / 'generic.rules').read_text())['groups'][0]['rules']}
    expected = [{'eval_time': '2h', 'alertname': alert,
                 'exp_alerts': [{'exp_labels': dict(rules[alert]['labels'], job=job, instance=instance),
                                 'exp_annotations': rules[alert]['annotations']}
                                for instance in firing.get(alert, [])]}
                for alert, job in ALERT_JOBS.items()]
    test = {'interval': '1m', 'input_series': series, 'alert_rule_test': expected}
    (tmp_path / 'test.yml').write_text(yaml.safe_dump(
        {'rule_files': ['generic.rules'], 'evaluation_interval': '1m', 'tests': [test]}))
    done = subprocess.run([PROMTOOL, 'test', 'rules', 'test.yml'], cwd=str(tmp_path), capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr


def test_reclaimable_slab_is_not_used_memory(tmp_path):
    series = host('controller1', MemTotal=100, MemAvailable=35, MemFree=5, Cached=10, Buffers=5)
    check(tmp_path, series, {})


def test_memory_that_cannot_be_freed_alerts(tmp_path):
    """Shared memory is in Cached, and the kernel cannot free it."""
    series = host('controller1', MemTotal=100, MemAvailable=3, MemFree=2, Cached=40, Buffers=1)
    check(tmp_path, series, {'HighMemoryUsage75PercentOnController': ['controller1'],
                             'HighMemoryUsage95PercentOnController': ['controller1']})


def test_the_shrinkable_part_of_the_arc_is_not_used_memory(tmp_path):
    series = host('controller1', MemTotal=100, MemAvailable=10, arc_size=60, arc_c_min=5,
                  MemFree=5, Cached=3, Buffers=2)
    check(tmp_path, series, {})


def test_an_arc_below_its_minimum_adds_nothing_and_takes_nothing(tmp_path):
    series = (host('controller1', MemTotal=100, MemAvailable=26, arc_size=2, arc_c_min=5, MemFree=2, Cached=40)
              + host('controller2', MemTotal=100, MemAvailable=24, arc_size=2, arc_c_min=5, MemFree=2, Cached=40))
    check(tmp_path, series, {'HighMemoryUsage75PercentOnController': ['controller2']})


def test_a_controller_without_zfs_is_judged_by_itself(tmp_path):
    series = (host('controller1', MemTotal=100, MemAvailable=10, arc_size=60, arc_c_min=5,
                   MemFree=5, Cached=3, Buffers=2)
              + host('controller2', MemTotal=100, MemAvailable=10, MemFree=2, Cached=40))
    check(tmp_path, series, {'HighMemoryUsage75PercentOnController': ['controller2']})


def test_swap_in_use_alerts(tmp_path):
    series = (host('controller1', SwapTotal=100, SwapFree=40, SwapCached=0)
              + host('node001', job='luna_nodes', SwapTotal=100, SwapFree=40, SwapCached=0))
    check(tmp_path, series, {'SwappingOnController': ['controller1'], 'SwappingOnNodes': ['node001']})


def test_swap_cache_and_a_host_without_swap_do_not_alert(tmp_path):
    """SwapCached counts pages that are back in memory and still have their copy in swap."""
    series = (host('controller1', SwapTotal=100, SwapFree=90, SwapCached=5)
              + host('controller2', SwapTotal=0, SwapFree=0, SwapCached=0)
              + host('node001', job='luna_nodes', SwapTotal=100, SwapFree=90, SwapCached=5)
              + host('node002', job='luna_nodes', SwapTotal=0, SwapFree=0, SwapCached=0))
    check(tmp_path, series, {})
