# Zadání pro Codex (GPT-6.3 Astra) — vlna 3: design a zařízení

Jsi **Tým B**. Implementuješ vizuální a responzivní vrstvu Assoluta. Logiku, backend
a texty už udělal Tým A (Opus). Tvoje práce pak půjde před **panel hodnotitelů**. Ten
každou položku přijme, nechá upravit, nebo zamítne. Proto **jedna položka = jeden
commit**.

## Kontext (povinně přečíst)

- `CLAUDE.md` v repu (konvence; hlavně §7 i18n, §9 flash, §21 demo, §22 Tailwind).
- Hlavní repo (jen ke čtení): `<workspace>/assoluto/docs/audit-runs/2026-12-12-polish/`
  - `fable.md` → sekce „Koncept pro zařízení" a nálezy RWD-*, UX-*
  - `codex.md` → tvůj vlastní review a koncept
  - `PLAN.md` § Vlna 3 a **`PLAN_REVIEW.md`** (Fablovy povinné úpravy — závazné)
  - `shots-before/` → výchozí screenshoty z `bef382f` (375/768/1024 s emulací dotyku,
    1280, 1920; tmavě 375/768/1280; `anon`/`app-*`/`client-*`), `layout.json`
    (vodorovné přetečení, výška hlavičky), `inventory.json` (odkazy, formuláře,
    pole, navigace).

## Nejtvrdší omezení

Aplikaci denně používají firmy, které jsou s ní spokojené. Musí se v ní okamžitě
zorientovat:
- **stejné sekce, pořadí, názvy a pozice primárních tlačítek**; žádný odkaz,
  formulář, pole ani položka navigace nesmí zmizet. Kontroluje to automat
  (`inventory_diff.py`) a jeho nesouhlas znamená zamítnutí;
- žádné změny v Pythonu kromě nezbytného kontextu pro šablonu (a i ten raději ne);
  žádné migrace, routy, logika, texty zpráv;
- **neměň** soubory `app/locale/**` a necommituj `app/static/css/app.css` (před
  commitem `git checkout app/static/css/app.css`). Nové texty pro uživatele (co nejméně)
  zapiš do `docs-rwd/i18n-rwd.tsv` ve worktree (sloupce `msgid<TAB>cs<TAB>de`).
  V šabloně použij `{{ _('…') }}`;
- `app.js`: přidávej **jen na konec IIFE** (horní bloky patří Týmu A);
- desktop s myší (1280+) se smí změnit jen minimálně (konzistence, nic nového).

## Položky (pořadí = pořadí commitů)

1. **W3-12 smoke** — `scripts/layout_smoke.py` (Playwright, `channel="chrome"`,
   `chromium_sandbox=True`; nikdy `--no-sandbox`). Inspirace:
   `<scratchpad>/shots2.py`.
   Pro klíčové stránky × 375/768/1024 (dotyk) a 1280 ověří: `scrollWidth ≤ šířka`
   a výšku hlavičky (jednořádková). Není součástí pytestu.
2. **W3-3 `input.css` základ:**
   - `@media (pointer: coarse)` pro pole (kromě checkbox/radio/hidden/file):
     16 px a min. výška 44 px;
   - `.link-action` jako dotykový cíl;
   - `html { color-scheme: light } html.dark { color-scheme: dark }`, **meta tag
     ponechat**;
   - `@media print`: skrýt `header`, `footer`, `#mobile-nav`, `[data-bulk-bar]`,
     `.no-print`, **ne `form`**. Ověřit `/dpa`;
   - komponenty `.btn`, `.btn-primary`, `.btn-secondary`, `.input`, `.card` přes
     `@apply` s hodnotami **dnešní většinové varianty**. Převádět jen šablony, kterých
     se dotkneš.
3. **W3-1 navigace:**
   - tým řádkově od `lg`, kontakt a web od `md` (kontakt se na 768 vejde), vše s
     **doslovnými názvy tříd** v obou větvích;
   - kritérium: hlavička jeden řádek (~56 px) na 1024 i 1280 v cs/en/de; jinak tým až
     od `xl`;
   - zásuvka do breakpointu: vlastní posuv `max-height: 100vh; max-height: 100dvh`
     minus hlavička, Správa a účet rozepsané pod sebou (ne plovoucí `<details>`),
     řádky ≥ 44 px, jazyky a téma v zásuvce. Přepínač tématu přes
     `data-theme-toggle` (ne duplicitní `id`), `aria-controls="mobile-nav"`;
   - aktivní sekce zvýrazněná (`aria-current="page"` při přesné shodě, vizuál i pro
     podstránky);
   - dropdowny v hlavičce zavírat Esc / klikem vedle;
   - viditelné tlačítko hledání (lupa) otevírá existující paletu (`_palette.html`,
     `palette.js`), na `lg+` hint `Ctrl K`.
4. **W3-4 seznamy:**
   - zakázky: tým tabulka od `lg`, kontakt od `md`; čísla, částky a data
     `whitespace-nowrap`; karta týmu ukazuje odpovědnou osobu a řazení podle termínu;
     „Vytvořeno" od `xl`;
   - `tests/test_order_detail_ui.py:268` vědomě uprav ve stejném commitu;
   - katalog, materiál, tým (`admin/users.html`) a audit → karty pod `lg` podle vzoru
     zakázek, **bez zdvojení formulářů a `id`**; kód / SKU jako `<a>`;
   - checkbox výběru s dotykovou plochou 44 px; bulk lišta s
     `env(safe-area-inset-bottom)` a s místem pod seznamem.
5. **W3-5 přehled:**
   - kompaktní statistiky na telefonu;
   - aktivita: číslo zakázky a přechod stavu se nezkracují (zalomení), na telefonu
     prvních 8 a zbytek v `<details>`;
   - tlačítko „Nová zakázka" v hlavičce (`/app/orders/new`, existující msgid
     `New order`);
   - `whitespace-nowrap` pro čísla a štítky stavu (`_status_badge.html`).
6. **W3-6 detail zakázky (jen vzhled):**
   - stepper: nastavit **`scrollLeft` obalu** (ne `scrollIntoView`) na aktuální krok
     a fade okraj; na telefonu „Krok N z M" v dělené podobě (§7);
   - akce v hlavičce v jedné řadě;
   - položky: `inputmode="decimal"`, `max-sm:pl-4` u množství, mini-popisky
     `text-xs text-slate-600 dark:text-slate-300`;
   - formulář „Přidat položku" s viditelnými popisky na telefonu;
   - odkazy v tmavém režimu `dark:text-brand-400`.
   - `_total_card.html` a OOB mechanismus **neměnit** (jen třídy).
7. **W3-7 detail zákazníka:** řádek kontaktu na telefonu (e-mail se zalamuje, akce na
   vlastním řádku), flash pod hlavičkou stránky.
8. **W3-8 SLA:** výchozí posun mřížky na poslední týdny (`scrollLeft`), čitelné
   číslice v buňkách (kontrast ≥ 4,5 : 1).
9. **W3-9 web:** sekce na plnou šířku (konec „krabice" na 1920). Blok `main_class`
   přepisuj **jen v šesti stránkách se sekcemi `-mx-4`**, ne ve `www_base`. Právní
   stránky nech. Srovnání s ERP na mobilu po blocích. Navigace webu bez lámání.
10. **Drobnosti:**
    - kontrast pomocných textů: informační `text-slate-400` → `text-slate-500` (světle);
    - profil: mezera mezi kartami (`admin/profile.html`).

**Vynech:** W3-10 (širší kontejner) a W3-11 (manifest/ikony).

## Prostředí

- Pracuješ ve worktree `<workspace>/assoluto-rwd` (větev
  `improve/rwd-codex`). Hlavní repo nepiš.
- Server s tvým kódem běží s `--reload` na **http://localhost:8002** (marketing) a
  **http://demo.localhost:8002** (tenant). Tým `vedouci@dilna-vzorova.example.com`,
  kontakt `nakup@ukazkova.example.com`, heslo `Demo-Shots-2026`. Nerestartuj ho.
  Data v DB `localhost:5433/portal` **nesmíš měnit**: žádné POSTy kromě přihlášení.
- Tailwind po úpravách šablon: `./scripts/build_tailwind.sh` (necommitovat výsledek).
- Testy **jen** proti vlastní DB:
  ```
  DATABASE_URL=postgresql+asyncpg://portal_app:portal_app@localhost:5433/portal_codex_test \
  DATABASE_SYNC_URL=postgresql+psycopg://portal:portal@localhost:5433/portal_codex_test \
  DATABASE_OWNER_URL=postgresql+asyncpg://portal:portal@localhost:5433/portal_codex_test \
  uv run pytest -q
  ```
  Nikdy bez těchto proměnných: výchozí DB patří Týmu A.
- Snímky a inventář tvé verze:
  `uv run --no-project --with playwright python -I <scratchpad>/shots2.py 8002 docs-rwd/shots-after`
  Brána: `python3 -I <scratchpad>/inventory_diff.py <workspace>/assoluto/docs/audit-runs/2026-12-12-polish/shots-before/inventory.json docs-rwd/shots-after/inventory.json`
  musí skončit `RESULT: OK` a přetečení musí být 0.

## Výstup

- Commity na `improve/rwd-codex`, jeden na položku, zpráva `feat(rwd): W3-x …`
  (s řádkem `Co-Authored-By: Codex GPT-6.3 Astra <noreply@openai.com>`).
- `docs-rwd/REPORT.md`: co jsi udělal po položkách, co jsi ověřil (čísla ze smoke a
  inventáře), co nešlo, rizika, která má panel zkontrolovat.
- `docs-rwd/i18n-rwd.tsv` s novými texty.
