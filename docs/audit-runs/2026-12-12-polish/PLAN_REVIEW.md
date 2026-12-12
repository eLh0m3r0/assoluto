# Revize plánu — Fable (2026-12-12)

Revidováno: [PLAN.md](PLAN.md) proti kódu. Žádný kód jsem neměnil, testy nespouštěl, na
server nešel žádný POST.

**Stav při revizi:** implementace už běží. Commit `c084dfe` obsahuje W1-1..W1-4, W1-6,
W1-7; v pracovním stromu jsou W2-4 a W2-6 a testy pro W2-1 a W2-9. Revize proto hodnotí
plán i to, co je už zapsané. W1-5 a celá vlna 3 ještě nezačaly.

## Verdikt: GO WITH CHANGES

- **Vlna 1 a 2:** pokračovat, s opravami 1–3 a 9–12.
- **Vlna 3:** nezačínat, dokud nejsou splněné body 4 a 5 (bod zmrazení, vlastní DB,
  výchozí screenshoty s dotykem). Jinak se nesloučí čistě a panel bude hodnotit
  screenshoty, které hlavní změnu neukazují.

Ověřeno a bez výhrad: W1-1, W1-2 (409 zůstává 409, test platí), W1-4, W1-6, W1-7,
W2-1 (`price_note` je volný text nájemce, prázdný = nic), W2-6 (`filters` jsou samé
řetězce), PDF je reportlab (tiskové CSS se ho netýká), honeypoty jsou schované inline
stylem (pravidlo pro dotyk je nerozbije).

## Povinné změny

1. **W1-5 — přesměrování 4xx podle `Referer`.**
   Problém: (a) 422 z validace je `RequestValidationError`, ne `StarletteHTTPException`
   — `http_exception_handler` ji nikdy neuvidí (`grep RequestValidationError app` → nic),
   takže příklad z nálezu zůstane JSON. (b) Cíl z `Referer` je nespolehlivý: stránka
   nemusí `error` vůbec vypisovat (hláška se tiše ztratí), `Referer` může chybět a u GET
   hrozí smyčka. (c) 413 z `BodySizeLimitMiddleware` je čisté ASGI a do handleru nedojde.
   Oprava: přesměrovat **jen ne-GET** a cíl odvodit **z cesty požadavku**, ne z
   `Referer`: `/app/orders/{uuid}/…` → `_order_redirect(uuid, error=…)` (ta stránka flash
   umí). Všechno ostatní → `errors/error.html` se **zachovaným stavovým kódem** a odkazem
   zpět. Stejná pravidla dát do nového handleru pro `RequestValidationError`.
   `_wants_html` neměnit — HTMX a testy posílají `*/*` a musí dál dostat JSON (6× `== 409`,
   33× `== 400` v `tests/`). Text vždy obecný přes `_t`, nikdy `exc.detail`.

2. **W1-3 (už v `c084dfe`) — `expected_total` teď následuje i cizí úpravu.**
   Problém: po jakémkoli vlastním autosave (i poznámky) se skryté pole přepíše na
   aktuální součet. Když mezitím cenu změnil kolega v jiném okně, potvrzení projde,
   přestože řádky na stránce ukazují staré ceny — přesně to LOGIC-2 dřív zastavila.
   Týká se jen týmu (kontakt v QUOTED položky upravovat nemůže).
   Oprava: v `htmx:configRequest` pro `.item-row` přidat parametr `page_total` =
   `data-expected-total` karty; server pošle OOB kartu jen když se `page_total` rovná
   součtu **před** `update_item`. Jinak vrátit řádek s hláškou „Zakázku mezitím změnil
   někdo jiný — obnovte stránku" a kartu neposílat. Test se dvěma relacemi.
   Dále: `blocked_reason`, `allow_incomplete` a `data-confirm` v `#order-status` zůstávají
   po nacenění poslední položky staré (karta říká „v pořádku", stepper „blokováno").
   Server je bezpečný; buď to zapsat do `CHANGES.md` jako známé, nebo přidat stejnou
   výzvu k obnovení. A odpověď `<tr>…</tr><div hx-swap-oob>` test ověřuje jen jako
   řetězec — do bodu 6 plánu doplnit ruční ověření v Chrome a iOS Safari.

3. **W2-15 — pořadí a umístění.**
   Problém: je poslední ve vlně 2, ale je to předpoklad všeho. `app.css` v pracovním
   stromu už je znovu zastaralý: chybí `dark:bg-red-950/30`, které `c084dfe` přidal do
   `app.js`. Necommitnutá změna se navíc do nového worktree nepřenese. A krok
   „build → diff" v `ci.yml` by při jakékoli odchylce zablokoval nasazení — `ci-gate`
   čeká na `--workflow ci.yml` — kvůli souboru, který produkce nepoužívá (Docker si CSS
   staví sám).
   Oprava: rozdělit. **W0 teď:** přestavět a commitnout `app.css`. **Kontrola v CI až
   po sloučení** a v samostatném workflow (ne `ci.yml`), aby nikdy nebránila nasazení.

4. **§3 — vlastnictví souborů se v plánu samo porušuje.**
   Problém: Tým A má úkoly v souborech Týmu B: W2-6 (`admin/audit.html`, už upraveno),
   W2-12 (`orders/list.html`), W2-14 (`orders/list.html`, `admin/audit.html`,
   `admin/users.html`, `customers/detail.html`), W2-11 (`www/_plans.html`,
   `www/_hero_mock.html`, `www/features.html`), W2-1/9/10/14 (`orders/detail.html`, nový
   `_total_card.html`). „Ohraničené bloky" nejsou nikde vymezené.
   Oprava — **bod zmrazení:** Tým A nejdřív dokončí a commitne všechny změny šablon z
   vlny 1 a 2. Worktree `improve/rwd-codex` vznikne až z tohoto commitu. Potom Tým A
   mění jen Python, testy a katalogy. Navíc:
   - `app/locale/**`: `pybabel update` přepíše 2128 řádků `#:` a binární `.mo` → jistý
     konflikt. Tým B přitom překlady potřebuje, jinak mu neprojde
     `test_cs_catalog_health` a `test_template_i18n_coverage`. Při slučování vzít
     `app/locale/**` celé od Týmu A; Tým B odevzdá `i18n-rwd.tsv` (msgid, cs, de); Opus
     pustí kanonický příkaz z §7 jednou a překlady doplní.
   - `app/static/css/app.css`: jeden minifikovaný řádek, konflikt vždy. Neslučovat,
     po sloučení přestavět.
   - `app.js`: bloky Týmu A jsou nahoře za CSRF; Tým B přidává jen na konec IIFE.
   - Tým B potřebuje **vlastní databázi a port**. `tests/conftest.py:255` míří
     výchozí hodnotou na stejnou DB `portal` jako dev server, takže pytest jednoho týmu
     smaže data druhému.
   - `docs/audit-runs/2026-12-12-polish/` je nesledovaný → ve worktree není. Předat
     absolutní cesty.

5. **W3-3, W3-12, §5 — hlavní změna vlny 3 není ničím ověřená.**
   Problém: `@media (pointer: coarse)` v desktopovém Chrome nikdy neplatí. Smoke skript
   ani screenshoty ho tedy neuvidí. Výchozí sada `shots/` navíc nemá šířku 1024, nemá
   tmavý režim na 768 a 15 tmavých snímků 1280 je přihlašovací stránka.
   Oprava: smoke i screenshoty pro 375 a 768 (a jednou 1024) pouštět s
   `has_touch=True, is_mobile=True`. **Před začátkem vlny 3** pořídit stejným skriptem
   výchozí sadu z `bef382f` (375/768/1024/1280/1920, světle i tmavě, tým i kontakt).
   Smoke umístit do `scripts/`, ne do `tests/` (`--strict-markers`, playwright není
   závislost). Konkrétní opravy pravidel:
   - Tisk: neskrývat `form` — každý uzel stepperu je formulář a „Odpovídá" je `select`
     ve formuláři; zmizely by z výtisku. Skrývat `header`, `footer`, `#mobile-nav`,
     `[data-bulk-bar]`, `.no-print`. Ověřit tisk `/dpa` (má vlastní pravidla).
   - `color-scheme`: meta tag **ponechat** a CSS přidat. Bez něj uvidí uživatel tmavého
     režimu před načtením CSS bílý záblesk.
   - `_item_row.html`: pole množství má na telefonu ~66 px (`max-sm:pl-10`); při 16 px se
     „1234,125" nevejde. Součástí W3-6 musí být `max-sm:pl-4` (Codex RWD-11).
   - `viewport-fit=cover` nepřidávat. Bez bočních `safe-area` odsazení zajede obsah na
     iPhonu na šířku pod výřez.

6. **W3-1 — breakpoint navigace.**
   Problém: kontaktní navigace se na 768 px vejde (`client-*-768.png` mají 768 px);
   plošný posun na `lg` jí bez důvodu vezme řádek — viditelná změna pro zákazníky, a v
   rozporu s W3-4 (kontakt zůstává na `md`). Fable měřil tým s „Přepnout" na 976 px při
   958 px dostupných — nevejde se ani na 1280. `scrollWidth` zalomení hlavičky nepozná.
   Oprava: tým `lg`, kontakt a web `md`, pokud měření projde. Obě větve s **doslovnými
   názvy tříd** (Tailwind čte šablony jako text; `{{ bp }}:flex` by z CSS vypadlo a
   navigace zmizela). Kritérium: výška hlavičky 56 px na 1024 i 1280 v cs/en/de,
   `tenant_admin` s platformní session a demo; jinak tým až od `xl`. Smoke měří i výšku
   hlavičky. Přepínač tématu v zásuvce: `id="theme-toggle"` by byl dvakrát a
   `initThemeToggle` bere `getElementById` → přejít na `data-theme-toggle`. Před
   `100dvh` dát náhradní `100vh`.

7. **W3-4 — test a duplicity.**
   `tests/test_order_detail_ui.py:268` připíná `'class="hidden px-4 py-3 text-left
   md:table-cell"'` pro tým → po změně na `lg` spadne. Upravit vědomě ve stejném commitu
   a uvést v `CHANGES.md`. Karty pro tým a kontakty nesmí zdvojit formuláře ani `id`
   (deaktivace, pozvánky): jedna instance v DOM, jen jiné rozložení.

8. **W3-6 — posun stepperu.**
   `scrollIntoView` posune i stránku (stepper je na telefonu pod ohybem) a pere se s
   kotvou v URL. Nastavovat jen `scrollLeft` obalu; u zrušené zakázky nic. „Krok N z 8"
   v dělené podobě (§7), s cs/de.

9. **W3-9 — právní stránky.**
   `www_base` dědí 11 šablon, ale jen 6 má sekce s `-mx-4`. `imprint`, `cookies`,
   `terms`, `dpa`, `privacy` spoléhají na `<main max-w-6xl px-4>`. Blok `main_class`
   přepsat **v těch šesti stránkách**, ne ve `www_base`. Smoke projde všech 11 +
   `/platform/login` a `/platform/signup`.

10. **W2-4 (v pracovním stromu) — `no-store` na náhledech.**
    Problém: náhled jde přes aplikaci z S3 (`download_bytes_async`). Bez mezipaměti se
    při každém otevření zakázky stáhnou všechny náhledy znovu — zpomalení a data na
    telefonu v dílně, kvůli nálezu, kde `private` už sdílené cache vylučuje.
    Oprava: `Cache-Control: private, no-cache` + `ETag` (ID přílohy, náhled se nemění)
    a `304` hned po kontrole přístupu, před dotazem na S3. Po odhlášení se náhled
    neukáže a přenos odpadne.

11. **W2-3 — přílohy.**
    ZIP je uvolnění zdokumentované kontroly (`attachment_service.py:99-103` mluví o
    archivech) a zákaz přípon uvnitř archivu neplatí → **bez výslovného rozhodnutí
    provozovatele ZIP nepřidávat**. XLSX/DOCX ano. Na `<input type="file">` nedávat
    `accept` (iOS omezí výběr fotek, neznámé CAD přípony zešednou). Příponu brát jako
    poslední, bez ohledu na velikost písmen. Demo pravidla (`demo_upload_refusal`)
    zůstávají přísnější — přidat test.

12. **W2-5 × W2-8 — zkrácení na 300 znaků.**
    `_flash.html` vypisuje i chyby vykreslené serverem; W2-8 má vypsat až 20 čísel
    (≈ 260 znaků + věta). Strop 500, nebo W2-8 vypíše nejvýš 8 čísel a „a N dalších".
    `replaceState` odstraní jen `notice` a `error`, ostatní parametry a kotvu nechá.

13. **§6 — pořadí ověření.**
    `pytest` smaže DB dev serveru. Pořadí: pytest → nový seed → `shots-after` → E2E.
    Jinak panel porovnává snímky nad jinými daty.

14. **Vlna 3 po položkách.**
    „Zamítnutá položka se vrátí" jde jen tehdy, když má každá W3 položka vlastní
    commit. Pořadí: W3-12 + výchozí snímky → W3-3 → W3-1 → W3-4 → ostatní.

## Chybí v plánu

- **Fable ANA-4, bezpečná polovina:** tlačítko „Nahrát" se po 5 s znovu povolí, i když
  přenos běží; druhé klepnutí ho zruší (`app.js`, „busy" stav). U
  `multipart/form-data` tlačítko nevracet. Přidat k W2-3. Počet notifikací nemění.
- **Fable UX-10** (informace v `text-slate-400`, 2,6 : 1) a **UX-6** (mezera v profilu;
  soubory jsou ve vlastnictví Týmu B, ale žádná W3 položka je nezmiňuje).
- **Codex BIZ-1, druhá půlka:** název archivované firmy v režimu čtení a v seznamu —
  ověřit, že se zobrazuje.

## Odložit nebo zmenšit

- **W3-11:** `base.html` sdílí web i portál; `start_url: /app` je na apexu špatně.
  Buď manifest jen z `app_base.html` bez `start_url`, nebo odložit.
- **W3-10:** hlavička zůstane na `max-w-6xl`, obsah seznamu se rozšíří → okraje se na
  monitoru rozejdou. Rozšířit obojí, nebo odložit.
- **W1-3** je závažností vlna 2 (falešný konflikt, žádná ztráta dat) a jediná položka
  s rizikem „medium". Je už zapsaná; platí bod 2.

## Panel hodnotitelů (§5)

Slabiny: Fable je autor konceptu i dva ze čtyř hodnotitelů; Opus je autor plánu, dvě
persony i ten, kdo opravuje „upravit". Hodnotí se po položkách W3, ale screenshot
jedné položce přiřadit nejde. Screenshoty neukážou, jestli něco **zmizelo**.

Návrh:
1. **Automatický inventář před/po** jako tvrdá brána před panelem: pro každou stránku
   a roli seznam odkazů (`href`), formulářů (`action`), textů tlačítek a položek
   navigace v pořadí. Cokoli chybí nebo změnilo pořadí = zamítnuto bez diskuse. To je
   jediná objektivní kontrola „najdu všechno tam, kde to bylo".
2. **Hodnotit matici stránka × šířka × role**, ne položky W3; verdikt se na položky
   mapuje až potom.
3. **Persony dostanou úkoly, ne obrázky:** „najdi zakázku 2026-000134 a změň stav",
   „nahraj fotku", „potvrď nabídku" — v prohlížeči s dotykovou emulací na 375 a 768.
   Bez znalosti plánu a zdůvodnění.
4. **Měřitelná kritéria** pro role 3 a 4: žádný vodorovný posuv, hlavička jeden řádek,
   cíle ≥ 44 px, kontrast ≥ 4,5 : 1, cs/en/de, světle i tmavě.
5. **Veto stálého uživatele:** „nenašel jsem" = zamítnuto bez ohledu na ostatní.
   Remíza = zamítnuto.
6. Roli 4 (regresní riziko) dát Codexovi `review` nad cizím kódem jen tehdy, když
   nehodnotí vlastní práci; jinak ji nechat Fablovi a roli 3 dát čerstvé instanci bez
   znalosti konceptu.

## Poznámka k PR

Repozitář je veřejný. `fable.md` popisuje SEC-1 (obejití allow-listu přes
`octet-stream`). Pokud se W2-3 zmenší nebo vypadne, nález před pushem redigovat.
