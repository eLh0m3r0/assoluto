"""Read-only layout smoke against a local seeded demo (only login uses POST).

Set LAYOUT_STAFF_EMAIL, LAYOUT_CONTACT_EMAIL and LAYOUT_PASSWORD, then run
uv run --no-project --with playwright python -I scripts/layout_smoke.py
Use --port to override 8002. Requires system Chrome with a working sandbox.
"""

import argparse
import os
import re
from collections import Counter
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

PUBLIC = (
    "/",
    "/features",
    "/pricing",
    "/security",
    "/self-hosted",
    "/contact",
    "/terms",
    "/privacy",
    "/dpa",
    "/cookies",
    "/imprint",
    "/platform/login",
    "/platform/signup",
)
COMMON = ("/app", "/app/orders", "/app/orders/new", "/app/assets")
STAFF = (
    "/app/customers",
    "/app/products",
    "/app/admin/users",
    "/app/admin/audit",
    "/app/admin/sla",
    "/app/admin/profile",
    "/app/admin/tenant-settings",
    "/app/admin/exports",
)
CONTACT = ("/app/me/team", "/app/me/profile")
SIZES = ((375, 812), (768, 1024), (1024, 768), (1280, 800))

# h-14 plus the bottom border. The fixed height alone misses wrapped text.
MEASURE = """() => {
  const header = document.querySelector('body > header');
  const nav = document.querySelector('#site-nav');
  const labels = nav.querySelectorAll(':scope > a, :scope > details > summary');
  const wrapped = [...labels].some(el => {
    if (!el.offsetWidth) return false;
    const range = document.createRange();
    range.selectNodeContents(el);
    return range.getBoundingClientRect().height > 30;
  });
  return [document.documentElement.scrollWidth, header.offsetHeight, wrapped,
          matchMedia('(pointer: coarse)').matches, document.documentElement.lang];
}"""


def login(browser, tenant, email, password):
    context = browser.new_context()
    page = context.new_page()
    page.goto(tenant + "/auth/login")
    page.fill("input[name=email]", email)
    page.fill("input[name=password]", password)
    page.locator("form button[type=submit]").first.click()
    page.wait_for_url(tenant + "/app**")
    state = context.storage_state()
    context.close()
    return state


def visit(page, url):
    response = page.goto(url)
    if not response or not response.ok or urlsplit(page.url).path != urlsplit(url).path:
        raise RuntimeError(
            f"Unexpected response for {url}: {response.status if response else 'none'} {page.url}"
        )


def detail(page, tenant, path, query=""):
    visit(page, tenant + path + query)
    links = page.locator("main a[href]").evaluate_all("els => els.map(a => a.pathname)")
    for href in links:
        if re.fullmatch(path + "/[a-f0-9-]{36}", href):
            return href
    raise RuntimeError(f"Seeded detail missing for {path}{query}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8002)
    args = parser.parse_args()
    apex = f"http://localhost:{args.port}"
    tenant = f"http://demo.localhost:{args.port}"
    counts = Counter()
    failures = 0
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", chromium_sandbox=True)
        for role, extra in (("public", ()), ("staff", STAFF), ("contact", CONTACT)):
            state = None
            urls = [apex + path for path in PUBLIC] + [tenant + "/auth/login"]
            if role != "public":
                state = login(
                    browser,
                    tenant,
                    os.environ[f"LAYOUT_{role.upper()}_EMAIL"],
                    os.environ["LAYOUT_PASSWORD"],
                )
                context = browser.new_context(storage_state=state)
                page = context.new_page()
                paths = [*COMMON, *extra, detail(page, tenant, "/app/orders")]
                if role == "staff":
                    paths.append(detail(page, tenant, "/app/customers"))
                    paths.append(detail(page, tenant, "/app/orders", "?status=in_production"))
                context.close()
                urls = [tenant + path for path in paths]
            for lang in ("cs", "en", "de"):
                for width, height in SIZES:
                    touch = width <= 1024
                    context = browser.new_context(
                        storage_state=state,
                        locale=lang,
                        is_mobile=touch,
                        has_touch=touch,
                        viewport={"width": width, "height": height},
                    )
                    page = context.new_page()
                    for url in urls:
                        try:
                            visit(page, url)
                        except RuntimeError as error:
                            # Missing operator settings can disable legal pages.
                            # Report those failures without losing the tenant checks.
                            print(role, lang, width, error)
                            failures += 1
                            continue
                        size, header, wrap, coarse, locale = page.evaluate(MEASURE)
                        counts[header] += 1
                        # Mobile Chrome may expand innerWidth to match overflowing content.
                        if (
                            size > width
                            or not 56 <= header <= 57
                            or wrap
                            or coarse != touch
                            or lang != locale
                        ):
                            failures += 1
                            print(
                                role,
                                lang,
                                width,
                                url,
                                f"{size=} {header=} {wrap=} {coarse=} {locale=}",
                            )
                        if url == apex + "/dpa":
                            page.emulate_media(media="print")
                            if (
                                not page.locator(".dpa-doc").is_visible()
                                or page.locator("body > header").is_visible()
                            ):
                                failures += 1
                                print(lang, width, "DPA print failed")
                            page.emulate_media(media="screen")
                    context.close()
        browser.close()
    print(f"{counts.total()} layouts, header heights {dict(counts)}, {failures} failures")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
