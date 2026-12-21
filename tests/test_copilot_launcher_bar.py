"""On a phone the assistant's toggle rests on top of the page's bottom bar instead of covering its last button."""
import pytest

from tests.copilot_launcher_rig import Rig, opened

pytest.importorskip('playwright.sync_api')

TABS = '<nav id="bar" style="height:56px;display:flex;flex:none"><a href="#a" style="flex:1">Hoy</a><a id="last" href="#b" style="flex:1">Más</a></nav>'
FULL = '<div style="height:100vh;display:flex;flex-direction:column"><main style="flex:1;overflow:auto">%s</main>%s</div>'
LONG = '<p style="height:90px">Una fila</p>' * 40
RESET = '<style>body{margin:0}</style>'

OVER = """(id) => { const a = document.querySelector('.hoard-copilot-toggle').getBoundingClientRect();
    const b = document.getElementById(id).getBoundingClientRect(); return a.bottom > b.top && a.right > b.left && a.left < b.right; }"""


@pytest.mark.parametrize('body', [
    FULL % ('<h1>Demo</h1>', TABS),
    FULL % (LONG, TABS),
    LONG + '<div style="position:fixed;left:0;right:0;bottom:0">' + TABS + '</div>',
], ids=['layout', 'layout-scrolling', 'fixed'])
def test_the_toggle_leaves_the_last_tab_free(body):
    rig = Rig(body=RESET + body)
    with opened(rig, viewport=(390, 844)) as page:
        page.goto(rig.url + '/')
        page.wait_for_selector('.hoard-copilot-toggle')
        page.wait_for_function(f"!({OVER})('last')", timeout=4000)
        page.locator('#last').click(timeout=2000)
        assert page.evaluate('location.hash') == '#b' and page.errors == []


@pytest.mark.parametrize('body', ['<h1>Demo</h1>', LONG, FULL % (LONG, '')], ids=['short', 'long', 'scrolling-pane'])
def test_without_a_bar_it_stays_in_its_corner(body):
    rig = Rig(body=RESET + body)
    with opened(rig, viewport=(390, 844)) as page:
        page.goto(rig.url + '/')
        page.wait_for_selector('.hoard-copilot-toggle')
        page.wait_for_timeout(700)
        assert page.evaluate("innerHeight - document.querySelector('.hoard-copilot-toggle').getBoundingClientRect().bottom") == 14


def test_the_place_the_page_gives_it_is_respected():
    rig = Rig("document.documentElement.style.setProperty('--hoard-copilot-bottom', '90px');", body=RESET + FULL % ('', TABS))
    with opened(rig, viewport=(390, 844)) as page:
        page.goto(rig.url + '/')
        page.wait_for_selector('.hoard-copilot-toggle')
        page.wait_for_timeout(700)
        assert page.evaluate("innerHeight - document.querySelector('.hoard-copilot-toggle').getBoundingClientRect().bottom") == 90
