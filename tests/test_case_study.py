"""The 4MEX case study: reachable, in all languages, the demo picture marked."""

from __future__ import annotations

import re

import pytest

from app.main import STATIC_DIR
from tests.test_marketing_truth import _assert_clean, home, www  # noqa: F401


@pytest.mark.parametrize(
    ("lang", "heading"),
    [
        ("cs", "Zákazník zadá zakázku a obě strany vidí její stav"),
        ("en", "The client places the order, both sides see its status"),
        ("de", "Der Kunde gibt den Auftrag auf, beide Seiten sehen den Status"),
    ],
)
async def test_case_study_renders_with_its_images(www, lang, heading) -> None:  # noqa: F811
    resp = await www.get("/case-studies/4mex", headers={"Accept-Language": lang})
    assert resp.status_code == 200
    html = resp.text
    assert heading in html
    _assert_clean(html)
    images = set(re.findall(r"img/case-4mex/([\w-]+\.webp)", html))
    assert {f"orders-{lang}.webp", f"orders-{lang}-small.webp", "punching.webp"} <= images
    for name in images:
        assert (STATIC_DIR / "img" / "case-4mex" / name).is_file(), name


async def test_case_study_marks_the_demo_picture_and_invents_no_quote(www) -> None:  # noqa: F811
    html = (await www.get("/case-studies/4mex", headers={"Accept-Language": "en"})).text
    assert "the data is made up" in html
    assert "<blockquote" not in html


async def test_case_study_is_in_sitemap_and_footer(www) -> None:  # noqa: F811
    assert "/case-studies/4mex</loc>" in (await www.get("/sitemap.xml")).text
    assert 'href="/case-studies/4mex"' in (await www.get("/features")).text


@pytest.mark.postgres
async def test_homepage_links_the_case_study(home) -> None:  # noqa: F811
    html = (await home.get("/", headers={"Accept-Language": "en"})).text
    assert "Read the case study" in html


async def test_pictures_are_served_as_images(www) -> None:  # noqa: F811
    resp = await www.get("/static/img/case-4mex/punching.webp")
    assert resp.headers["content-type"] == "image/webp"
