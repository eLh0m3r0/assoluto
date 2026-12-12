# Finální code review — Tým A (Fable, 2026-12-12)

Rozsah: `git diff bef382f..125e8b3` (7 commitů, vlna 1 + 2). Vlna 3 a worktree
`assoluto-rwd` nejsou součástí. Kód jsem neměnil.

## Verdikt

**Sloučit až po opravě A-1** (sada je na `125e8b3` červená, CI by PR neprošlo).
Ostatní nálezy jsou P2/P3; žádná regrese v dosud fungujícím toku jsem nenašel.
Čtyři P2 doporučuji opravit před PR, jsou to drobné zásahy.

| ID | Sev. | Shrnutí |
|---|---|---|
| A-1 | **P1** | EN katalog má fuzzy položku `Attach to → Switch to`; 2 testy v `test_cs_catalog_health.py` padají |
| A-2 | P2 | `archived client` koliduje s auditním slovesem — v úpravě zakázky se cs/de zobrazí „— archivoval/a zákazníka" |
| A-3 | P2 | Stránka exportů zahodí `queue` — po chybě / z formuláře se exportuje víc, než uživatel viděl (W1-6 napůl) |
| A-4 | P2 | Zákaz přípon jde obejít dlouhým názvem (ořez na 255 znaků až po kontrole) a tečkou na konci |
| A-5 | P2 | Příliš velký soubor z prohlížeče dál končí syrovým JSON 413 z `BodySizeLimitMiddleware` |
| A-6 … A-17 | P3 | viz níže |

## Co jsem ověřil a jak

- Četl celý diff + okolní kód (`main.py` handlery, `orders_patch_item`, `attachments.py`,
  `attachment_service.py`, `exports.py`, `accounting_export.py`, `pdf_service.py`,
  šablony, `app.js`, vendored `htmx.min.js` 2.0.4).
- `pytest` celá sada na `125e8b3`: viz „Stav sady" na konci. `ruff check`,
  `ruff format --check`, `mypy app/` — čisté. Tailwind build do dočasného souboru je
  bajt po bajtu shodný s commitnutým `app.css`.
- Vlastní sondy (dočasné testy mimo repozitář, lokální DB `portal`): chybové handlery
  (422/400/409 → flash, chybová stránka, 401 s různými `Referer`), autosave se
  `page_expected_total` i bez, „poslední cena", okrajové názvy souborů, export s `queue`.
- **Chrome (skutečný prohlížeč, vendored htmx 2.0.4 + `app.js` z větve)**: odpověď
  `<tr>…</tr><div id="order-total-card" hx-swap-oob="true">` se rozparsuje na dva
  sourozence, řádek se vymění, karta se vymění mimo pořadí a posluchač
  `htmx:oobAfterSwap` přepíše obě pole `expected_total` (300.00 → 450.00). Žádný
  zbloudilý `<div>` v tabulce. Provedeno jen v DOM přihlašovací stránky, bez POST.
- Katalogy: 26 nových msgid, všechny mají cs i de překlad, žádný `%`, složené závorky
  `{mb}` / `{numbers}` sedí, cs/de bez fuzzy.

---

## P1 — musí se opravit

### A-1 · EN katalog: fuzzy `Attach to` → `Switch to`, sada je červená

- **Kde:** `app/locale/en/LC_MESSAGES/messages.po:4271-4273` (zavedeno v `50ff201`).
- **Co se stane:** `pybabel update` přiřadil novému msgid `Attach to` (W2-14, popisek
  u přílohy) fuzzy překlad `Switch to`. Padají
  `tests/test_cs_catalog_health.py::test_en_catalog_has_no_fuzzy_entries` a
  `::test_en_catalog_msgstrs_are_empty_or_match_msgid`. CI na PR bude červené a
  `ci-gate` nasazení odmítne. Za běhu se chyba neprojeví (fuzzy se do `.mo`
  nekompiluje), ale stačí jedno `pybabel compile -f` a popisek zní „Switch to".
- **Oprava:** v EN katalogu smazat řádek `#, fuzzy` a vyprázdnit `msgstr ""`, pak
  `uv run pybabel compile -d app/locale`. Zkontrolovat, že `git grep -n "^#, fuzzy"
  app/locale` nic nevrací.

---

## P2 — mělo by se opravit

### A-2 · `archived client` je už obsazené msgid (auditní sloveso)

- **Kde:** `app/templates/orders/edit.html:31`; kolize s
  `app/templates/_audit_labels.html:69` (`'customer.archived': _('archived client')`).
- **Co se stane:** msgid se sdílí, překlad je sloveso do auditního logu: cs
  „archivoval/a zákazníka", de „hat Kunden archiviert". V úpravě zakázky
  archivovaného zákazníka (W1-1) tak výběr ukazuje
  `ACME (12345678) — archivoval/a zákazníka`. Výchozí jazyk aplikace je čeština, takže
  to uvidí každý, kdo opravu W1-1 potřebuje.
- **Oprava:** jiné msgid, např. `{{ _('archived') }}` s překladem cs „archivováno",
  de „archiviert" (nebo `pgettext`). Přidat do testu
  `test_edit_form_keeps_an_archived_customer_selected` kontrolu textu v `<option>`.

### A-3 · Stránka exportů zahodí `queue`

- **Kde:** `app/routers/exports.py:179-185` (kontext `filters` bez `queue`),
  `app/templates/admin/exports.html:18-21` (skrytá pole jen `q` a `assigned`);
  `_FORWARDED_PARAMS` na řádku 63-73 přitom `queue` přenáší.
- **Co se stane:** seznam otevřený z fronty starých nabídek (`stale_quotes`) → „Export
  do POHODA" → výchozí stavy (potvrzeno a dál) ∩ fronta (QUOTED) = nic → přesměrování
  na `/app/admin/exports?queue=…&error=…`. Formulář na té stránce `queue` nemá
  (sondou ověřeno s `queue=awaiting_quote`: přesměrování parametr nese, stránka pole
  `name="queue"` neobsahuje). Uživatel zaškrtne „Naceněno", odešle a dostane **všechny**
  naceněné zakázky, ne jen ty z fronty. Totéž po chybě „příliš mnoho zakázek" u fronty
  „Po termínu". Je to přesně vada W1-6, jen o krok dál; test pokrývá pouze CSV.
- **Oprava:** do `filters` přidat `"queue": params.get("queue") if … in WORK_QUEUES
  else ""`, do šablony `{% if filters.queue %}<input type="hidden" name="queue" …>` a
  viditelný řádek „Fronta: …" (uživatel má vědět, že je export zúžený). Test:
  `GET /app/admin/exports?queue=overdue` obsahuje `name="queue"`; POHODA export
  s `queue` vrací jen zakázky z fronty.

### A-4 · Zákaz přípon jde obejít ořezem názvu a tečkou na konci

- **Kde:** `app/services/attachment_service.py:74-81` (`is_allowed_upload` kontroluje
  syrový název) vs. `:177` (`filename.rsplit("/", 1)[-1][:255]` se ukládá až potom).
- **Co se stane (ověřeno sondou):**
  - název `"A"*251 + ".exe.pdf"` s `application/octet-stream` projde (končí `.pdf`) a
    uloží se jako `AAAA….exe` — ke stažení se nabízí `.exe`;
  - `evil.exe.` projde (Windows tečku na konci při uložení zahodí → `evil.exe`).
  Soubor se dál jen stahuje (`Content-Disposition: attachment`), takže to není XSS,
  ale commit výslovně slibuje „refused even as octet-stream" a tohle je ta jediná
  kontrola, kterou W2-3 přidává. Vyžaduje přihlášeného uživatele a ručně složený
  požadavek.
- **Oprava:** název nejdřív normalizovat stejně jako při ukládání a kontrolovat až
  výsledek: `name = filename.replace("\\", "/").rsplit("/", 1)[-1][:255].lower().rstrip(". ")`.
  Ideálně jedna funkce `stored_filename()` použitá na obou místech. Do
  `test_upload_allow_list` přidat oba případy.

### A-5 · Příliš velký soubor z prohlížeče dál skončí syrovým JSON

- **Kde:** `app/security/body_limit.py:50-52, 70-83`; hláška v
  `app/routers/attachments.py:133-138` se k uživateli skoro nedostane.
- **Co se stane:** prohlížeč posílá `Content-Length`. Je-li soubor větší než limit
  + 1 MB (`FORM_OVERHEAD_BYTES`), odpoví čisté ASGI middleware `{"detail":"Request
  body too large"}` s `Connection: close` dřív, než se cokoli dostane k routeru nebo
  k novému handleru (v Chrome často rovnou `ERR_CONNECTION_RESET`). Nová hláška
  „Soubor je větší než {mb} MB" platí jen pro úzké pásmo limit … limit + 1 MB. Commit
  `50ff201` přitom 413 uvádí mezi vyřešenými; v revizi plánu to byl bod 1 (c).
  Není to regrese — chování je stejné jako dřív, zmírňuje ho nový text s limitem
  u formuláře.
- **Oprava (bez rizika pro server):** kontrola v prohlížeči. Na `<input type="file">`
  dát `data-max-bytes="{{ max_upload_bytes }}"` a `data-too-large="…"` (přeložená věta),
  v `app.js` v obsluze `submit` před „busy" stavem: `if (file.size > max) {
  event.preventDefault(); ukázat hlášku u pole; }`. Middleware neměnit.

---

## P3 — drobnosti

### A-6 · Chybějící `page_expected_total` se hlásí jako „změnil někdo jiný"

- **Kde:** `app/routers/orders.py:1374, 1433`.
- **Co se stane:** když parametr nepřijde vůbec (záložka otevřená před nasazením má
  starý `app.js`; jakýkoli klient bez JS), je `page_in_sync` False a u řádku se ukáže
  „Uloženo. Zakázku mezitím změnil někdo jiný…" — nepravdivě (ověřeno sondou).
- **Oprava:** `stale_total = row_error is None and page_expected_total is not None
  and not page_in_sync`. Kartu bez parametru dál neposílat.

### A-7 · Dva rychlé autosave na pomalé lince → falešné „změnil někdo jiný", a to natrvalo

- **Kde:** `app/templates/orders/_item_row.html:23-31`, `app/static/js/app.js:25-35`.
- **Co se stane:** uživatel změní cenu na řádku 1 a hned na řádku 2. Když odpověď
  prvního požadavku nedorazí dřív, než druhý odejde (mobilní data v dílně), nese druhý
  starou částku → server kartu nepošle a řádek 2 hlásí cizí změnu. Karta pak zůstane
  stará do obnovení stránky, takže totéž hlásí každé další uložení a potvrzení skončí
  na LOGIC-2. Bezpečné, ale matoucí — a je to hlavní scénář, kvůli kterému W1-3 vznikl.
- **Oprava:** na `<tr>` přidat `hx-sync="closest tbody:queue all"`. htmx pak požadavky
  z jedné stránky řadí za sebou a `htmx:configRequest` druhého proběhne až po výměně
  karty. Ověřit v prohlížeči se zpomalenou sítí.

### A-8 · Kontrola `page_in_sync` není atomická

- **Kde:** `app/routers/orders.py:1373-1374` (čtení) vs. `update_item` (zápis, bez
  zámku řádku zakázky).
- **Co se stane:** dvě relace uloží položku ve stejných milisekundách; obě přečtou
  starou částku, obě jsou „v synchronu" a druhá dostane kartu se součtem včetně cizí
  změny. Okno je velmi úzké a LOGIC-2 při potvrzení součet přepočítává, jen přestane
  chránit právě v tomto případě.
- **Oprava:** zakázku v `orders_patch_item` načíst `with_for_update()` (nebo porovnat
  částku až po zámku). Stačí poznámka v `CHANGES.md`, pokud se nechá být.

### A-9 · `htmx:beforeSwap` vymění i odpověď, která není HTML

- **Kde:** `app/static/js/app.js:56-62`.
- **Co se stane:** 422 z FastAPI validace je JSON (`Accept: */*`); `shouldSwap = true`
  by jím nahradil celý `<tr>` (řádek zmizí, v tabulce zůstane text JSON). Z UI dnes
  nedosažitelné (pole jsou řetězce s výchozí hodnotou), ale router 422 jako fragment
  nikdy nevrací.
- **Oprava:** vyměňovat jen 409, nebo přidat podmínku
  `/text\/html/.test(d.xhr.getResponseHeader("Content-Type") || "")`.

### A-10 · Ukládá se MIME typ od klienta i u souborů přijatých jen podle přípony

- **Kde:** `app/services/attachment_service.py:81, 178`; S3 `ContentType` v
  `app/routers/attachments.py` (`upload_fileobj_async(..., content_type=attachment.content_type)`).
- **Co se stane (ověřeno sondou):** `evil.dxf` s `text/html` a `evil.stl` s
  `image/svg+xml` se přijmou a typ se uloží do DB i do S3 (druhý navíc jako
  `kind=photo`, generátor náhledu selže s varováním v logu). Před změnou byly oba
  odmítnuté. Stažení jde vždy přes `Content-Disposition: attachment`, takže se nic
  nevykreslí, ale je to zbytečné uvolnění.
- **Oprava:** když typ není v `ALLOWED_CONTENT_TYPES` a soubor prošel jen příponou,
  uložit `application/octet-stream` (a podle toho určit `kind`).

### A-11 · Seznam zakázaných přípon má mezery

- **Kde:** `app/services/attachment_service.py:66-71`.
- **Co chybí:** `.xlsb`, `.xlam`, `.xla`, `.ppam`, `.msp`, `.cpl`, `.chm`, `.mht`,
  `.mhtml`, `.shtml`, `.xht`, `.url`, `.scf`, `.apk`, `.dmg`, `.pkg`, `.deb`, `.py`,
  `.php`, `.pl`; staré `.xls` / `.doc` s makry projdou jako `octet-stream` (stejně
  jako dřív). Zakazovací seznam nebude nikdy úplný — stačí doplnit nejběžnější a
  v `CHANGES.md` říct, že jde o pojistku, ne o záruku.

### A-12 · `update_order_header` délku názvu nehlídá

- **Kde:** `app/services/order_service.py:1463-1465`.
- **Co se stane:** W1-4 hlídá 255 znaků při vytvoření; při úpravě jen `maxlength`
  v prohlížeči. Ručně složený POST na `/app/orders/{id}/edit` s delším názvem skončí
  `DataError` → 500.
- **Oprava:** stejná podmínka `len(title) > ORDER_TITLE_MAX → OrderError` (router ji
  už vrací jako chybu formuláře).

### A-13 · Hláška „unknown customer" při přesunu na archivovaného zákazníka

- **Kde:** `app/services/order_service.py:1480` → router ukáže `str(exc)`.
- **Co se stane:** anglický technický text ve formuláři. Dosažitelné jen se starým
  formulářem (zákazník archivován po načtení). Stačí přeložená věta „Zákazník je
  archivovaný."

### A-14 · Nápověda u nahrávání ve veřejném demu ukazuje obecné limity

- **Kde:** `app/templates/orders/detail.html:654-656`, `app/routers/orders.py:912`.
- **Co se stane:** demo přijímá jen obrázky a PDF do 2 MB, nápověda slibuje „Do N MB ·
  …, STEP, STL, XLSX, DOCX". Návštěvník dema nahraje STEP a dostane odmítnutí.
- **Oprava:** při `request.state.public_demo` vypsat limity dema.

### A-15 · Porovnání hostitele u `Referer` včetně portu

- **Kde:** `app/main.py:581`.
- **Co se stane:** Caddy posílá `Host {host}` bez portu; `Referer` z prohlížeče port
  má, pokud je nestandardní. Na 443 se shodují (ověřeno proti `docker/Caddyfile:33`),
  na jiném portu by `next` tiše vypadl (bezpečné selhání, žádný open redirect —
  `//evil`, `\`, `..` i cizí host končí bez `next`, ověřeno sondou).
- **Oprava (volitelná):** porovnávat `referer.hostname == request.url.hostname`.

### A-16 · Tlačítko „Nahrát" zůstane po přerušení neaktivní

- **Kde:** `app/static/js/app.js:225, 234`.
- **Co se stane:** když uživatel nahrávání zastaví (Esc / Stop), stránka nenaviguje
  a tlačítko se už neodblokuje bez obnovení. Vědomý kompromis; stačí poznámka, nebo
  delší pojistka (např. 10 minut) místo žádné.

### A-17 · Testy, které nic nedokazují nebo chybějí

- `tests/test_polish_2026_12.py:122` `test_rejected_autosave_does_not_carry_the_total_card`
  neposílá `page_expected_total`, takže kartu by nedostal ani úspěšný požadavek. Poslat
  `"300.00"`.
- `:534-536` — `if page.status_code == 422:` je podmíněná kontrola (dnes se vykoná, ale
  při změně `/set-lang` projde naprázdno) a `_ = uuid4` je zbytek. Dát `assert
  page.status_code == 422` a zkontrolovat i text stránky.
- Větev `StarletteHTTPException` nového handleru (400 / 409 → flash na zakázce, 413,
  chybová stránka mimo zakázku) nemá žádný test — testuje se jen
  `RequestValidationError`. Ručně ověřeno, že funguje (409 → `?error=Tuto akci už nelze
  provést…`, 400 → obecná hláška, `GET /app/orders/not-a-uuid` → stránka 422 s odkazem
  na `/app`).
- `:323` `assert "—" in text` platí i bez opravy (pomlčku tiskne buňka ceny položky);
  dokazuje jen `"0,00" not in text`.
- Bez testu: W2-10 (číslo a stav u „poslední ceny" — ručně ověřeno:
  `poslední cena 12,50 Kč (2026-000001, Koncept, 12.12.2026)`), W2-8 strop 10 čísel,
  export POHODA s `queue`, přísnější pravidla dema pro nové typy (revize plánu bod 11).

### Poznámky bez nálezu (k zápisu do `CHANGES.md`)

- Po nacenění poslední položky autosavem zůstane stepper (`blocked_reason`,
  `allow_incomplete`, `data-confirm`) starý do obnovení stránky. Server je bezpečný,
  směr je vždy konzervativní (autosave cenu smazat neumí). Revize plánu bod 2.
- `/app/attachments/{id}/delete` s 4xx jde na obecnou chybovou stránku s odkazem na
  `/app`, ne zpět na zakázku (cesta nenese ID zakázky).

---

## Ověřeno bez výhrad

- **`main.py` handlery:** HTMX (vendored 2.0.4 neposílá `Accept`, XHR → `*/*`), testovací
  klienti, Stripe webhook a `fetch` dál dostávají JSON. Vlastní `HTMLResponse(…, 400)`
  formuláře (signup, login, zákazníci, nastavení) handler nevidí — žádné překreslení se
  neztratí. Přesměrování jen pro ne-GET na `/app/orders/{uuid}/…`, cíl z cesty, text
  vždy přes `_t`; smyčka nehrozí (GET nikdy nepřesměrovává). 403/404/`TenantUnavailable`
  beze změny. Demo guard je middleware před handlerem.
- **401 u POST:** `next` jen ze `Referer` se stejným hostitelem, přes `_safe_next_path`,
  dotaz správně zakódovaný; na produkci je `Referrer-Policy: same-origin`, takže
  prohlížeč `Referer` pošle. `notice=session_expired` má překlad.
- **W1-3:** formát `data-expected-total` a `total_before` je totožný
  (`f"{Decimal:.2f}"`, prázdný řetězec pro NULL); `evt.detail.parameters[x] = …`
  v htmx 2.0.4 funguje (proxy nad `FormData`, i pro prázdný řetězec); věta „Potvrzujete
  X Kč" je jen pro kontakt, který v QUOTED položky upravovat nemůže, takže se nerozejde
  se skrytým polem.
- **Přílohy:** `_refuse` v `except` větvích buď vrací, nebo vyhazuje `HTTPException`,
  sousední `except` ji nezachytí; před odmítnutím se do DB nic nezapíše, takže commit
  po přesměrování nic neuloží. Pořadí: obecný limit → demo → typ. Náhled: 304 až po
  kontrole přístupu, `Cache-Control` middleware nepřepisuje.
- **Export:** `queue` jen pro tým a jen z `WORK_QUEUES`; `stale_quote_days` stejné jako
  v seznamu; dávkové načtení jmen zákazníků zachová archivované.
- **PDF:** tabulka součtů nemá styly vázané na číslo řádku; pomlčka a poznámka fungují.
- **Cenová poznámka:** autoescape je zapnutý, `whitespace-pre-line` na jednořádkovém
  uzlu bez úvodních mezer.
- **i18n:** `.format()` na `_()` v Jinja vrací `Markup` a argumenty escapuje; žádné `%`.
- **Signup:** logika `namespace` vybere první chybné pole v pořadí formuláře, bez chyb
  zůstává `company_name`.
- **Flash:** `replaceState` maže jen `notice` a `error`, ostatní parametry a kotvu
  nechává; odkazy na export se skládají na serveru.
- **`duplicate_order`:** `OrderError` může přijít jen z úvodních kontrol `create_order`,
  před jakýmkoli zápisem — žádná napůl vytvořená kopie.
- **CI:** `css-fresh.yml` je mimo `ci.yml`, stejný pin `actions/checkout`.

## Stav sady na `125e8b3`

- `uv run pytest -q` (celá sada, lokální DB `portal`): **1158 passed, 2 skipped,
  2 failed**. Obě selhání jsou A-1 (`tests/test_cs_catalog_health.py`, EN katalog);
  dvě přeskočení jsou XSD testy exportu (XSD nejsou v repozitáři).
- `uv run ruff check .` — bez nálezu. `uv run ruff format --check .` — 323 souborů
  v pořádku. `uv run mypy app/` — bez nálezu (118 souborů).
- Tailwind: čerstvý build je shodný s commitnutým `app/static/css/app.css`.

Po opravě A-1 pustit celou sadu znovu; DB dev serveru je po mém běhu sady prázdná
(pytest ji maže) — před screenshoty znovu seed (revize plánu bod 13).
