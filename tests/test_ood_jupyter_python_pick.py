"""The Python the OOD Jupyter module picks for the user's virtual environment.

The module's own function is run by a Lua interpreter against made-up PATH directories.
"""
import os
import shutil
import subprocess

TEMPLATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'site', 'roles', 'trinity',
                        'ood-apps', 'templates', 'jupyter', 'module.lua.j2')
TOOLS = ('find', 'tr', 'sort', 'tail', 'which')


def pick_function():
    with open(TEMPLATE) as handle:
        lines = handle.read().splitlines()
    start = lines.index('local function get_highest_python()')
    return '\n'.join(lines[start:lines.index('end', start) + 1])


def picked(tmp_path, *directories):
    """Run the function with PATH set to the given directories, each a list of executable names."""
    tools = tmp_path / 'tools'
    tools.mkdir()
    for tool in TOOLS:
        os.symlink(shutil.which(tool), tools / tool)
    path = []
    for number, names in enumerate(directories):
        directory = tmp_path / ('bin%d' % number)
        directory.mkdir()
        for name in names:
            (directory / name).write_text('')
            (directory / name).chmod(0o755)
        assert sorted(os.listdir(directory)) == sorted(names)
        path.append(str(directory))
    script = 'LmodError = error\n%s\nio.write(get_highest_python())\n' % pick_function()
    done = subprocess.run([shutil.which('lua'), '-e', script], env={'PATH': ':'.join(path + [str(tools)])},
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return os.path.relpath(done.stdout, tmp_path)


def test_a_config_script_is_never_picked(tmp_path):
    names = ['python3', 'python3.14', 'python3.14-config', 'python3.14-x86_64-config']
    assert picked(tmp_path, names) == 'bin0/python3.14'


def test_a_free_threaded_build_is_never_picked(tmp_path):
    assert picked(tmp_path, ['python3', 'python3.14', 'python3.14t']) == 'bin0/python3.14'


def test_the_higher_version_is_picked_whichever_directory_holds_it(tmp_path):
    """A version is a number: 3.14 is higher than 3.9 in any directory, whatever the paths sort as."""
    assert picked(tmp_path, ['python3.14'], ['python3.9', 'python3.12']) == 'bin0/python3.14'


def test_python3_is_picked_when_no_numbered_version_exists(tmp_path):
    assert picked(tmp_path, ['python3', 'python3-config']) == 'bin0/python3'
