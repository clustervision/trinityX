"""The Dex sign-in page the ood role installs, and the theme folder that page loads from.

Dex does not start on a template it cannot render, so the page is held to the fields and functions
of the stock page. A missing file or a link to another host would only show in a browser, so what
the page loads is held to what the role ships.
"""
import os
import re

import yaml

ROLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'site', 'roles', 'trinity', 'ood')
DEX = os.path.join(ROLE, 'files', 'branding', 'TrinityX', 'dex')
THEME = os.path.join(DEX, 'theme')
# Dex's own web folder, which the portal configuration leaves at its default.
WEB = '/usr/share/ondemand-dex/web'
# What the stock password.html uses, the same in every Dex release the role installs.
FIELDS = {'PostURL', 'Username', 'UsernamePrompt', 'Invalid', 'BackLink', 'ReqPath'}
WORDS = {'if', 'else', 'end', 'url', 'extra', 'lower'}
# Files of the stock theme the page keeps.
STOCK = {'theme/favicon.svg', 'theme/favicon.png'}
# Shipped but not loaded: the licence travels with the fonts.
UNLOADED = {'fonts/LICENSE'}


def read(*parts):
    with open(os.path.join(*parts), encoding='utf-8') as handle:
        return handle.read()


def install_task(src):
    """The one task of the role that copies src."""
    tasks = yaml.safe_load(read(ROLE, 'tasks', 'main.yml'))
    found = [task for task in tasks if task.get('ansible.builtin.copy', {}).get('src') == src]
    assert len(found) == 1, src
    return found[0]


def theme_url():
    """Where Dex serves the theme folder, taken from the task that copies it."""
    dest = install_task('branding/TrinityX/dex/theme/')['ansible.builtin.copy']['dest']
    web, _, folder = dest.rstrip('/').partition('/themes/ondemand/')
    assert web == WEB and folder, dest
    return 'theme/%s/' % folder


def actions(page):
    return [action.strip() for action in re.findall(r'{{(.*?)}}', page)]


def test_the_page_uses_only_what_the_stock_page_uses():
    found = actions(read(DEX, 'password.html'))
    for action in found:
        bare = re.sub(r'"[^"]*"', '', action)
        assert set(re.findall(r'\.(\w+)', bare)) <= FIELDS, action
        assert set(re.findall(r'(?<![.\w])[a-z]\w*', bare)) <= WORDS, action
    assert len([action for action in found if action.startswith('if ')]) == found.count('end')


def test_the_page_loads_what_the_role_ships_and_nothing_else():
    page, prefix = read(DEX, 'password.html'), theme_url()
    loaded = set(re.findall(r'url \.ReqPath "([^"]+)"', page)) - STOCK
    assert loaded and all(path.startswith(prefix) for path in loaded), loaded
    loaded = {path[len(prefix):] for path in loaded}
    for sheet in sorted(path for path in loaded if path.endswith('.css')):
        loaded |= {os.path.normpath(os.path.join(os.path.dirname(sheet), path)).replace(os.sep, '/')
                   for path in re.findall(r'''url\(\s*['"]?([^'")\s]+)''', read(THEME, sheet))}
    shipped = {os.path.relpath(os.path.join(folder, name), THEME).replace(os.sep, '/')
               for folder, _, names in os.walk(THEME) for name in names}
    assert loaded == shipped - UNLOADED


def test_the_page_loads_nothing_from_another_host():
    sheets = [os.path.join(folder, name) for folder, _, names in os.walk(THEME) for name in names
              if name.endswith('.css')]
    for path in [os.path.join(DEX, 'password.html')] + sheets:
        assert not re.search(r'//\w', read(path)), path


def test_the_form_signs_in_as_the_stock_page_does():
    page = read(DEX, 'password.html')
    assert 'method="post" action="{{ .PostURL }}"' in page
    # The names are what Dex reads; the ids are what the end-to-end tests fill in.
    for attribute in ('name="login"', 'name="password"', 'id="username"', 'id="password"', 'id="submit-login"'):
        assert attribute in page, attribute
    assert re.search(r'{{ if \.Invalid }}\s*<p class="login__error" role="alert"', page)


def test_the_page_is_installed_with_its_theme_and_dex_restarts():
    theme, page = install_task('branding/TrinityX/dex/theme/'), install_task('branding/TrinityX/dex/password.html')
    assert page['ansible.builtin.copy']['dest'] == WEB + '/templates/password.html'
    # Dex reads its templates only when it starts.
    assert page.get('notify') == 'Restart ondemand-dex'
    # One without the other is a page with no styling.
    assert (theme.get('when'), theme.get('tags')) == (page.get('when'), page.get('tags'))
