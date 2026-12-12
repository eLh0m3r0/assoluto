# Polish review 2026-12-12 — Fable

Revidovaný commit `bef382f`. Role: ANA / ARCH / SEC / BIZ / UX / RWD.
Žádný kód nebyl změněn, na produkci ani na lokální server nešel žádný POST.

## Shrnutí

- **Telefon je v dobrém stavu tam, kde se na něm už pracovalo** (seznam zakázek jako karty, položky zakázky ve dvou řádcích). **Nejslabší je pásmo 768–1100 px**: staff navigace se nevejde, celá stránka dostane vodorovný posuv a seznam zakázek je tabulka s řádky vysokými 105–125 px. Na tabletu na výšku je aplikace dnes horší než na telefonu.
- **Dvě tiché chyby berou uživateli práci**: neúspěšné automatické uložení položky se nikdy nezobrazí (server chybu vyrenderuje, HTMX ji zahodí) a chyby 400/409/413/422 se v prohlížeči ukážou jako holý JSON (typicky nepovolený typ přílohy).
- **Formulářové prvky nejsou stavěné na dotyk**: 95 ze 134 polí má písmo 14 px (iOS Safari při fokusu zoomuje stránku), tlačítka a pole mají 30–38 px, řádkové akce 16 px. Jde to opravit na jednom místě — `input.css` je dnes prázdný (6 řádků) a všechno je rozkopírované v šablonách (14 variant primárního tlačítka, 27 variant pole).
- **Široký monitor nic nezíská**: obsah končí na 1152 px, seznam zakázek má i na 1920 px dvouřádkové buňky a marketingový web vypadá jako „krabice“ s šedými okraji.
- **Byznys a bezpečnost bez vážného nálezu.** Dvě věci stojí za opravu: cenová poznámka (DPH) je jen v PDF, ne na obrazovce, kde zákazník částku potvrzuje; a web slibuje typy souborů, které upload odmítne — přitom allow-list jde obejít deklarací `application/octet-stream`.

## Poznámka k evidenci

- První sada screenshotů byla pořízená se zastaralým `app/static/css/app.css` (build z 2026-07-26, chybělo ~85 tříd včetně `md:table-cell` a všech `max-sm:*`). Všechny vizuální nálezy níže jsou **znovu ověřené na přegenerovaných screenshotech** (soubory s časem ≥ 13:55) nebo na statické reprodukci s produkčním CSS. Nálezy, které způsobovalo jen chybějící CSS (seznam zakázek jen se sloupcem „Název“, mini-popisky v položkách na desktopu), jsou vyřazené. Příčina je nález ARCH-1.
- „Repro“ = ručně složený HTML výřez ze šablony + `https://assoluto.eu/static/css/app.css`, vykreslený v headless Chrome a změřený přes `scrollWidth` / `getBoundingClientRect`. Font metriky se od reálného zařízení mohou lišit o jednotky px.
- Přihlášené stránky jsem nemohl procházet živě (přihlášení je POST). Co je odvozené jen z kódu, je označené `unverified`.

---

## P1

### RWD-1 — Staff navigace se mezi 768 a ~1100 px nevejde a rozbije šířku celé stránky
- Severity: P1
- Status vs 2026-10-03: new
- Evidence: všechny `app-*-768.png` mají šířku 1007 px místo 768 (klientské `client-*-768.png` mají 768). Repro: nav potřebuje 854–933 px; dokument přetéká až do šířky ~1005 px, „Materiál zákazníka“ se láme na dva řádky až do ~1100 px. S odkazem „↔ Přepnout“ (`app_base.html:141-148`, admin s platformní session) potřebuje 976 px, ale v kontejneru `max-w-6xl` je jen ~958 px → láme se **i na 1280 px a výš**. Příčina: `base.html:59-60` přepíná na řádkovou navigaci už od `md`, `app_base.html:105-198` má 6 odkazů + Správa + avatar se jménem + téma + jazyky bez `whitespace-nowrap`.
- Dopad: každý staff uživatel na tabletu na výšku (768–834 px) a na telefonu na šířku (812 px): stránka jezdí do stran, avatar s odhlášením, přepínač tématu a jazyky jsou mimo obrazovku. Majitel firmy (má platformní session) vidí dvouřádkovou navigaci i na notebooku.
- Návrh: v `base.html` změnit `md:flex` → `lg:flex` u `#site-nav` a `md:hidden` → `lg:hidden` u `#nav-toggle` a `#mobile-nav` (do 1023 px hamburger se stejnými položkami ve stejném pořadí). V `app_base.html` přidat odkazům `whitespace-nowrap`, jméno u avataru `hidden xl:inline` (iniciála zůstává), u „Přepnout“ text `hidden 2xl:inline` (ikona + `title`/`aria-label` zůstanou), padding `px-2.5 xl:px-3`. Ověřit měřením `scrollWidth` na 1024/1280 (viz ARCH-4).
- Riziko změny pro stávající uživatele: low (na tabletu se místo rozbité lišty objeví hamburger; položky a pořadí beze změny)
- Effort: S

### ANA-1 — Neúspěšné automatické uložení položky zakázky se uživateli nikdy neukáže
- Severity: P1
- Status vs 2026-10-03: new
- Evidence: `app/routers/orders.py:1343-1346` — při `ForbiddenTransition` handler vyrenderuje řádek s hláškou „This order can no longer be edited.“ a vrátí ho se **stavem 409**. Vendorované htmx 2.0.4 má výchozí `responseHandling: [{code:"[45]..", swap:false, error:true}]` (`app/static/vendor/htmx.min.js`), takže odpověď 4xx se do stránky nevloží. `app/static/js/app.js` má jediný htmx listener (`htmx:configRequest`, ř. 25) — žádný `htmx:responseError` ani `htmx:sendError`. Test `tests/test_orders_item_autosave.py:201-223` ověřuje jen HTTP odpověď, ne prohlížeč. Stejně tiše skončí výpadek sítě, 5xx i vypršelá session (`_wants_html` v `app/main.py:491` vrací pro `Accept: */*` JSON 401).
- Dopad: uživatel přepíše cenu nebo množství, indikátor „Ukládám…“ zmizí a v poli zůstane jeho hodnota — vypadá to uloženě. Typicky: zakázku mezitím zákazník potvrdil / kolega posunul, nebo vypadla Wi-Fi v dílně. Dodavatel pak počítá s cenou, která v systému není.
- Návrh: (1) v `orders.py` vracet řádek s chybou jako **200** (chyba je v těle, test upravit), nebo v `app.js` v `htmx:beforeSwap` povolit swap pro 409/422 u `.item-row`. (2) V `app.js` přidat `htmx:responseError` + `htmx:sendError`: řádku přidat červený rámeček a text z `data-save-failed` na `<tbody>` (přeložený přes `_()` v `orders/detail.html`), např. „Neuloženo — obnovte stránku a zkuste to znovu.“
- Riziko změny pro stávající uživatele: none
- Effort: S

---

## P2

### RWD-2 — Seznam zakázek je na tabletu nečitelná tabulka a na širokém monitoru nevyužívá místo
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `app-orders-768.png` (nový): 9 sloupců, sloupec „Termín“ uříznutý, „Vytvořeno“ mimo obraz, řádky přes 4–5 řádků textu, číslo zalomené „2026-/000140“; stránka 2438 px na 20 zakázek. Repro: při 768 px tabulka 885 px v obalu 718 px (posuv 167 px, řádky 105–125 px), při 834 px stále posuv 101 px, při 1024 px řádky 85–105 px, od 1180 px 65 px — **a stejně i na 1920 px**, protože obsah končí na `max-w-6xl` (`app-orders-1920.png`). Příčina: `orders/list.html:114-135,155-214` přepíná karty → tabulka na `md`; buňky čísla a data nemají `whitespace-nowrap`.
- Dopad: plánovač s tabletem v dílně vidí méně než na telefonu, kde karty fungují dobře. Na monitoru v kanceláři je vidět ~10 zakázek místo ~18.
- Návrh: v `orders/list.html` nahradit u karet/sloupců `md:` → `lg:` (karty do 1023 px, na tabletu ve dvou sloupcích nejsou potřeba — stačí plná šířka). Buňkám čísla, částky, termínu a data přidat `whitespace-nowrap`; sloupec „Vytvořeno“ `hidden xl:table-cell`. Pro seznamové stránky povolit širší kontejner (viz koncept).
- Riziko změny pro stávající uživatele: low
- Effort: S

### RWD-3 — Pole formulářů mají 14 px a 30–38 px na výšku: iOS zoomuje a na dotyk se špatně trefují
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: skript přes `app/templates/**`: 95 ze 134 viditelných `input/select/textarea` má `text-sm` nebo `text-xs` (app 65/101, platform 27/29). Např. přihlášení `auth/login.html:26-36`, filtry `orders/list.html:45-76`, řádek položky `orders/_item_row.html:54-56,66-68` (`px-2 py-1 text-sm` ≈ 30 px), komentář `orders/detail.html:709`. Naopak `orders/form.html:18-20` `text-sm` nemá — nekonzistence. Číselná pole (`_item_row.html`, `detail.html:554,563`, `products/form.html`, `assets/detail.html`) nemají `inputmode="decimal"`.
- Dopad: na iPhonu se při klepnutí do pole stránka přiblíží a uživatel ji musí ručně oddalovat — při přihlášení, filtrování, psaní komentáře i zadávání cen. Malá pole v řádku položky se v rukavicích / palcem netrefují.
- Návrh: jedno pravidlo v `app/static/css/input.css` za `@tailwind utilities`: `@media (pointer: coarse) { input:not([type=checkbox]):not([type=radio]), select:not([hidden]), textarea:not([hidden]) { font-size: 16px; min-height: 44px; } }` (specificita vyšší než `.text-sm`, propíše se do všech šablon bez jejich úprav). Číselným polím doplnit `inputmode="decimal"`.
- Riziko změny pro stávající uživatele: none (desktop s myší beze změny)
- Effort: S

### RWD-4 — Mobilní menu: rozbalovací nabídky plavou přes obsah, na šířku nejde dosáhnout na odhlášení
- Severity: P2
- Status vs 2026-10-03: persisted (UX-22) — chybějící přepínač tématu a aktivní položka; zbytek new
- Evidence: `base.html:109-112` vkládá do zásuvky `self.nav()`, tedy desktopové `<details>` s `absolute right-0 w-48/w-56` (`app_base.html:122,163`). Repro s produkčním CSS: otevřené menu avataru překryje řádek jazyků a obsah stránky; pilulka avataru se roztáhne na celou šířku. Otevřená hlavička má 407 px a je `sticky top-0` (`base.html:41`) bez `max-height` — při výšce okna ~290–375 px (telefon na šířku) leží „Odhlásit se“ na 448–484 px a nedá se k němu doscrollovat. Odkazy mají 32 px, hamburger 36×36 px, jazyky 16 px. Přepínač tématu je jen v desktopové větvi (`base.html:67-88`); žádný odkaz nemá `aria-current`.
- Dopad: každý uživatel na telefonu; menu působí nedodělaně a na šířku se z aplikace nelze odhlásit.
- Návrh: v `app_base.html` vyčlenit obsah navigace do partialu `_nav_links.html` s parametrem `mobile`; v mobilní větvi vypsat položky Správy a účtu **rovnou pod sebe** (malý šedý nadpis „Správa“, pak odkazy, pak e-mail, Profil, Odhlásit) místo `<details>`. `#mobile-nav` dát `max-h-[calc(100dvh-3.5rem)] overflow-y-auto`, odkazům `py-2.5` (≥ 44 px). Přepínač tématu zopakovat v řádku s jazyky. Aktivní sekci označit `aria-current="page"` + `text-slate-900 bg-slate-100` podle `request.url.path`.
- Riziko změny pro stávající uživatele: low
- Effort: M

### RWD-5 — Katalog, Materiál zákazníka, Tým a Auditní log nemají mobilní podobu
- Severity: P2
- Status vs 2026-10-03: new; řádky bez odkazu = persisted (UX-05) u katalogu a materiálu
- Evidence: `app-products-375.png` — vidět jen SKU, Název, Zákazník; cena, jednotka a „Upravit“ jsou za vodorovným posuvem bez nápovědy (`products/list.html:16-54`). `app-assets-375.png` — sloupec „Stav“ (množství) uříznutý (`assets/list.html:19-50`). `app-users-375.png` — role uříznutá, stav a akce mimo obraz (`admin/users.html:16-97`). `app-audit-375.png` — vidět jen „Kdy“ a „Autor“, stránka 7063 px (`admin/audit.html:93-101`). Řádky katalogu a materiálu mají jen `data-href` na `<tr>`, žádný `<a>` — klávesnicí se neotevřou.
- Dopad: operátor u regálu nevidí to hlavní — kolik materiálu zákazníka je skladem, kolik položka stojí.
- Návrh: převzít vzor ze `orders/list.html` (karta v první buňce, ostatní sloupce `hidden lg:table-cell`): katalog — SKU + název, pod tím zákazník · cena / jednotka; materiál — kód + název, vpravo množství tučně, pod tím zákazník · umístění; tým — jméno + štítek stavu, pod tím e-mail · role, akce na vlastním řádku; audit — čas · autor, pod tím akce a entita, změna v `<details>`. Kód / SKU udělat odkazem (`<a>`), jako je číslo zakázky.
- Riziko změny pro stávající uživatele: low
- Effort: M

### RWD-6 — Stepper stavu na telefonu neukáže aktuální krok u pozdějších stavů
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `orders/detail.html:326-327` — `overflow-x-auto` + `min-w-[34rem]` (544 px). `app-order-detail-375.png`, `client-order-detail-375.png`: vidět je 4,5 kroku z 8, pátý je uříznutý („Ve vý“), bez stínu nebo šipky. U zakázky ve stavu Ve výrobě / Připraveno / Dodáno je po načtení aktuální krok mimo obraz (`unverified` — screenshot je jen pro stav Koncept, plyne z rozměrů).
- Dopad: zákazník, který si na telefonu otevře zakázku, aby zjistil stav, vidí čtyři zelené fajfky a ne to, kde zakázka je. Štítek stavu u nadpisu to částečně zachraňuje.
- Návrh: v `app.js` po načtení `document.querySelector('[aria-current="step"]')?.scrollIntoView({inline:'center', block:'nearest'})`. Nad stepper na `<sm` přidat řádek „Krok 5 z 8 · Ve výrobě“ (`sm:hidden`). Obalu dát pravý přechod (`mask-image` v `input.css`) jako signál, že se dá posouvat.
- Riziko změny pro stávající uživatele: none
- Effort: S

### RWD-7 — Marketingový web je na širokém monitoru „krabice“ a na 768 px se láme navigace
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `www-home-1920.png` — bílý blok hero s viditelnými okraji uprostřed, kolem šedé pruhy (pixel 100,300 = `#f9fafb`, 700,300 = `#fff`); oddělovače sekcí končí na 1152 px. Příčina: sekce v `www/index.html:13` používají `-mx-4 sm:-mx-6`, aby „vytekly“, ale jen k okraji `<main class="mx-auto max-w-6xl …">` z `base.html:140`. `www-home-768.png` — „Vlastní hosting“ a „Přihlásit se“ zalomené na dva řádky (`www/www_base.html:68-91`; na produkci je navíc „Živé demo“).
- Dopad: první dojem nového zájemce na desktopu — web působí jako šablona vložená do cizí stránky.
- Návrh: v `base.html` udělat třídy `<main>` blokem (`{% block main_class %}`), ve `www_base.html` ho přepsat na `w-full flex-1`; sekcím nechat pozadí na plnou šířku a obsah vnitřním `mx-auto max-w-6xl px-4 sm:px-6` (odstranit záporné marginy). Navigace: řeší změna breakpointu z RWD-1 + `whitespace-nowrap`.
- Riziko změny pro stávající uživatele: none (jen veřejný web)
- Effort: M

### ANA-2 — Chyby 400/409/413/422 se uživateli zobrazí jako holý JSON
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `app/main.py:541-547` — HTML stránku dostane jen 403/404, vše ostatní `JSONResponse({"detail": …})`. Ověřeno živě: `curl -H 'Accept: text/html' http://localhost:8000/set-lang` → `422 application/json`. V routerech je přes 30 takových `raise HTTPException`, mj. nepovolený typ přílohy a příliš velký soubor (`app/routers/attachments.py:119-124,164-167`), přidání položky do zakázky, kterou mezitím někdo posunul (`app/routers/orders.py:1226-1231`), smazání položky (`:1418-1419`), přechod stavu (`:1711-1712`).
- Dopad: zákazník nahraje Excel s kusovníkem a uvidí bílou stránku s `{"detail":"content type 'application/vnd.openxml…' is not allowed; accepted: PDF, PNG/JPEG/WebP images, DWG/DXF drawings"}` — anglicky, bez cesty zpět. Totéž při práci ve starém tabu. Porušuje konvenci CLAUDE.md §9 (flash i na chybové cestě).
- Návrh: v `http_exception_handler` pro `_wants_html` a stavy 400/409/413/422: je-li `Referer` stejného originu a cesta pod `/app/`, vrátit `303` na něj s `?error=` (obecná přeložená hláška přes `_t`; pro upload konkrétní „Tento typ souboru nelze nahrát. Povolené: …“ / „Soubor je větší než 50 MB.“). Jinak vyrenderovat novou `errors/error.html` ve stylu `404.html`.
- Riziko změny pro stávající uživatele: none
- Effort: S

### ANA-3 — Hledání (Ctrl/Cmd+K) nemá žádné viditelné tlačítko
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `app/templates/_palette.html:1-12` + `app/static/js/palette.js:88-93` — paleta se otevírá jen klávesovou zkratkou; v šablonách není žádný spouštěč (`grep palette app/templates` → jen `_palette*.html` a `base.html`). Na žádném screenshotu není ikona lupy.
- Dopad: na telefonu a tabletu hledání neexistuje; na desktopu o něm ví jen ten, komu to někdo řekl. Přitom „najdi zakázku podle čísla“ je nejčastější dotaz v dílně.
- Návrh: do hlavičky (`base.html`, vedle hamburgeru na mobilu a před avatarem na desktopu, jen pro `principal`) přidat tlačítko s lupou `data-palette-open`, `aria-label="{{ _('Search') }}"`; na `lg+` s nenápadným `Ctrl K`. V `palette.js` přidat obsluhu kliknutí. Paletě na telefonu dát `pt-4` místo `pt-20` a vstupu 16 px.
- Riziko změny pro stávající uživatele: low (přibude jedna ikona, nic se neposouvá)
- Effort: S

### ANA-4 — Přílohy jdou nahrát jen po jedné a bez ukazatele průběhu
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `orders/detail.html:659` — `<input type="file" name="file" required>` bez `multiple`; `app/routers/attachments.py:77-83` přijímá jeden `UploadFile`. Stav „busy“ v `app/static/js/app.js:147-177` po 5 s tlačítko znovu povolí, i když upload běží.
- Dopad: pět fotek dílu z telefonu = pětkrát vybrat soubor, odeslat, počkat na reload. U 30MB výkresu přes mobilní data tlačítko po 5 s vypadá, že se nic neděje; druhé klepnutí první upload zruší a začne znovu.
- Návrh: `multiple` na vstup, v routeru `files: list[UploadFile]` se smyčkou přes stávající `create_attachment_row` (limit např. 10 souborů na odeslání, flash „Nahráno N souborů“; `ensure_within_limit` zůstává na každém). Formulářům s `enctype="multipart/form-data"` v `app.js` nevracet tlačítko po 5 s a ukázat text „Nahrávám…“.
- Riziko změny pro stávající uživatele: none (jeden soubor funguje jako dosud)
- Effort: M

### ANA-5 — Zákazník nemá na Přehledu tlačítko „Nová zakázka“
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `dashboard/index.html:267-275` — jediná cesta je textová věta „Novou zakázku založíte v sekci Zakázky → Nová zakázka“ úplně dole; na `client-dashboard-375.png` je na y ≈ 2400 px, pod 20 řádky aktivity. Hlavička Přehledu (`:6-15`) žádnou akci nemá. Totéž platí pro staff.
- Dopad: zákazník, který portál otevírá jednou za čas kvůli nové objednávce, hledá, kde začít.
- Návrh: do hlavičky Přehledu vpravo přidat stejné tlačítko jako v seznamu zakázek (`/app/orders/new`, text „Nová zakázka“), pro oba typy uživatelů. Větu dole ponechat.
- Riziko změny pro stávající uživatele: none (čistě přidaný prvek)
- Effort: S

### BIZ-1 — Poznámka k cenám (DPH) je jen v PDF, ne tam, kde zákazník částku potvrzuje
- Severity: P2
- Status vs 2026-10-03: persisted (LOGIC-17) — PDF opraveno, obrazovka a e-mail ne
- Evidence: `price_note` se používá jen v `app/services/pdf_service.py:542-544` a v nastavení (`admin/tenant_settings.html:54-61`); `grep price_note app/templates/orders app/email` → nic. Zákazník potvrzuje na obrazovce: „Potvrzujete **51 050 Kč**“ (`orders/detail.html:359-363`), karta „Naceněná částka“ (`:233-237`) bez údaje o DPH.
- Dopad: zákazník potvrdí částku a neví, zda je s DPH. U B2B zakázky je to 21 % rozdíl a typický zdroj sporu po dodání.
- Návrh: v `orders/detail.html` vypsat `tenant` cenovou poznámku malým písmem pod částkou v kartě a pod větou „Potvrzujete …“ (stejná funkce jako v PDF, `app/services/price_note.py`); totéž do e-mailu s nabídkou. Když poznámka není vyplněná, nic nezobrazovat (jako dnes PDF).
- Riziko změny pro stávající uživatele: none
- Effort: S

### BIZ-2 — Web slibuje typy souborů, které upload odmítne
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: ceník (`www-pricing-375.png`, „Výkresy a přílohy — PDF, DWG, DXF, STEP, STL a obrázky do 50 MB“) a homepage („PDF, PNG, DWG, DXF, STEP“). `app/services/attachment_service.py:26-37` povoluje jen PDF, PNG, JPEG, WebP, čtyři DWG/DXF typy a `application/octet-stream`. STEP/STL projdou jen tehdy, když je prohlížeč pošle jako `octet-stream`; `model/step`, `model/stl`, `application/vnd.ms-pki.stl` (Windows pro `.stl`) budou odmítnuty (`unverified` — které prohlížeče co posílají, jsem netestoval). Jistě odmítnuté: XLSX, DOCX, ZIP, GIF, TIFF, HEIC — přitom makro `file_type` v `orders/detail.html:86-109` má pro ně popisky.
- Dopad: zákazník nahraje STL nebo Excel s kusovníkem a dostane chybu z ANA-2. Rozpor „slib na webu vs. realita“.
- Návrh: rozhodovat podle **přípony** (allow-list: pdf, png, jpg, jpeg, webp, dwg, dxf, step, stp, stl, igs, iges + po rozhodnutí xlsx, docx, zip), deklarovaný MIME brát jen jako doplněk; chybová hláška vyjmenuje povolené typy česky. Řeší zároveň SEC-1.
- Riziko změny pro stávající uživatele: none (co dnes projde, projde dál)
- Effort: S

### UX-1 — „Poslední aktivita“ na telefonu uřízne to hlavní: číslo zakázky a změnu stavu
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `dashboard/index.html:181` — celý řádek je `truncate`. `app-dashboard-375.png`, `client-dashboard-375.png`: „Lenka Dvořáková okomentoval/a 2026-…“, „Tomáš Kučera změnil/a stav 2026-000…“; přechod „Ve výrobě → Připraveno“ (vidět na 768 px) na telefonu chybí úplně. 20 takových řádků (≈ 1200 px) stojí před „Posledními zakázkami“.
- Dopad: feed na telefonu říká jen „někdo něco udělal“; na otázku „co se stalo s mou zakázkou“ neodpoví.
- Návrh: v `dashboard/index.html:181` nahradit `truncate` za `sm:truncate` (na telefonu zalomit na 2 řádky) a přechod stavu dát na vlastní řádek (`block sm:inline`). Na `<sm` zobrazit prvních 8 položek, zbytek do `<details>` „Zobrazit starší“.
- Riziko změny pro stávající uživatele: none
- Effort: S

### UX-2 — Detail zákazníka: řádek kontaktu se na telefonu rozpadá a flash je uprostřed stránky
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `app-customer-detail-375.png` — e-mail se láme uprostřed a přetéká přes šipku, štítek „Správce za zákazníka“ je rozdělený na dva řádky, vpravo se mačká stav a „Deaktivovat“. Úprava kontaktu se otevírá jen 12px šipkou bez popisku (`customers/detail.html:145-166`). `_flash.html` je vložený až **pod seznam kontaktů** (`customers/detail.html:244`), ne pod nadpis jako všude jinde — po archivaci nebo uložení je potvrzení mimo obrazovku.
- Dopad: správa kontaktů je druhá nejčastější administrativní činnost; na telefonu působí rozbitě a potvrzení akce uživatel nevidí.
- Návrh: `_flash.html` přesunout pod hlavičku stránky (jako v `orders/detail.html:167`). Řádku kontaktu dát na `<sm` `flex-col items-stretch`: `<details>` na plnou šířku, stav + akce na vlastním řádku; e-mailu `break-all`, štítku role `whitespace-nowrap`. K šipce přidat text „Upravit“ (`text-xs`), ať je jasné, že řádek jde rozbalit.
- Riziko změny pro stávající uživatele: low (flash se objeví nahoře místo dole)
- Effort: S

### UX-3 — Stejné prvky vypadají na různých stránkách různě; `input.css` je prázdný
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: skript přes šablony: **14 variant** primárního tlačítka na 70 výskytů (42× `bg-brand-600 font-medium rounded-md px-4 py-2`, vedle toho `font-semibold`, `rounded-lg`, `py-2.5`, `bg-blue-600` — např. „Přidat položku“ `orders/detail.html:575` vs. „Nahrát“ `:671` na téže stránce), **27 variant** vstupního pole (105× `rounded-md`, 22× `rounded-lg`), karty `rounded-lg border-slate-200` (59×) vs. `rounded-xl border-gray-200` na Přehledu (6×), `gray-*` (110×) vedle `slate-*` (1830×). `app/static/css/input.css` má 6 řádků a žádnou komponentu.
- Dopad: drobné, ale všudypřítomné rozdíly dělají dojem „skládačky“. Hlavně: každá globální úprava (RWD-3, RWD-10, fokus, kontrast) dnes znamená sáhnout do 60 šablon.
- Návrh: v `input.css` zavést `@layer components` s `.btn`, `.btn-primary`, `.btn-secondary`, `.btn-danger`, `.link-action`, `.input`, `.card`, `.badge` (přes `@apply`, hodnoty = dnešní nejčastější varianta, takže vzhled většiny stránek se nezmění). Šablony převádět postupně, začít `orders/*` a `dashboard/`. Na konci nahradit `gray-*` → `slate-*` a `bg-blue-600` → `bg-brand-600`.
- Riziko změny pro stávající uživatele: low (sjednocení na většinovou variantu)
- Effort: L (jádro v `input.css` S, převod šablon postupně)

### ARCH-1 — Zakomitovaný `app.css` se rozchází se šablonami a nic to nehlídá
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `git log -- app/static/css/app.css` → poslední build `d65161b` z 2026-07-26; proti produkčnímu CSS chybělo ~85 tříd (`md:table-cell`, všechny `max-sm:*`, `sm:hidden`, `lg:grid-cols-5` …). Produkce je v pořádku (Dockerfile builduje Tailwind, `Dockerfile:51-60`), ale lokální server, screenshoty a prohlížečové E2E běžely se špatným CSS — první sada screenshotů tohoto kola ukazovala seznam zakázek jen se sloupcem „Název“. `.gitignore:50-53` soubor popisuje jako „stub“.
- Dopad: vývojář (i AI agent) ladí vzhled proti jinému CSS, než jaké dostane zákazník; vizuální review a E2E dávají falešné nálezy nebo falešný klid.
- Návrh: buď `app.css` přestat verzovat a generovat při startu dev serveru (`scripts/build_tailwind.sh` z `make dev` / lifespan v `APP_ENV=development`), nebo přidat do CI krok „build Tailwind → `git diff --exit-code app/static/css/app.css`“. Do `CLAUDE.md` řádek „před screenshoty / E2E spusť `./scripts/build_tailwind.sh`“.
- Riziko změny pro stávající uživatele: none
- Effort: S

---

## P3

### RWD-8 — Lišta hromadných akcí na telefonu zabere čtvrtinu obrazovky a překryje stránkování
- Severity: P3
- Status vs 2026-10-03: new
- Evidence: `orders/list.html:225-255` — `fixed inset-x-0 bottom-0`, uvnitř počet + select + zaškrtávátko s textem + dvě tlačítka ve `flex-wrap`; bez `padding-bottom: env(safe-area-inset-bottom)` a bez spodního odsazení stránky. `unverified` vizuálně (stav po zaškrtnutí není ve screenshotech; plyne z tříd).
- Dopad: na iPhonu lišta zasahuje pod domovský indikátor a zakrývá „Další →“.
- Návrh: liště `pb-[max(0.75rem,env(safe-area-inset-bottom))]`, na `<sm` select a tlačítko „Použít“ na plnou šířku, „Zrušit výběr“ jako ikona ×; když je lišta vidět, přidat `<main>` třídu `pb-40` (v `syncBulkBar` v `app.js`). Do `<meta name="viewport">` doplnit `viewport-fit=cover`.
- Riziko změny pro stávající uživatele: none
- Effort: S

### RWD-9 — Chybí tiskový styl
- Severity: P3
- Status vs 2026-10-03: new
- Evidence: `grep -r 'print:' app/templates` → 0; jediný `@media print` je ve `www/dpa.html:33`. Tisk detailu nebo seznamu zakázek vytiskne lepivou hlavičku, formuláře, tlačítka i patičku.
- Dopad: kdo si tiskne seznam zakázek na dílnu (PDF je jen pro jednu zakázku), dostane stránku plnou ovládacích prvků.
- Návrh: v `input.css` `@media print { header, footer, form, [data-bulk-bar], #mobile-nav, .no-print { display:none !important } main { max-width:none; padding:0 } .card { box-shadow:none; break-inside:avoid } a { text-decoration:none; color:inherit } }`; výjimku pro tabulky uvnitř formuláře (`#orders-bulk-form { display:block !important }`, skrýt jen sloupec zaškrtávátek).
- Riziko změny pro stávající uživatele: none
- Effort: S

### RWD-10 — Dotykové cíle pod 44 px: řádkové akce, stránkování, hamburger
- Severity: P3
- Status vs 2026-10-03: new
- Evidence: „Smazat“ u položky a přílohy (`orders/_item_row.html:110`, `orders/detail.html:642`), „Upravit“ u slíbeného termínu (`:272`), „Deaktivovat“ (`customers/detail.html:225`, `admin/users.html:74`) — holý text `text-xs` ≈ 16 px na výšku; stránkování `px-3 py-1.5 text-xs` ≈ 28 px (`orders/list.html:269-278`); hamburger 36×36 px (`base.html:50-51`, repro); patička webu `text-xs` odkazy těsně u sebe (`www/www_base.html:94-108`, `www-home-375.png` dole).
- Dopad: překlepy na telefonu; u „Smazat“ a „Deaktivovat“ sice chrání potvrzení, ale je to otravné.
- Návrh: v `input.css` komponenta `.link-action { @apply inline-flex items-center min-h-[44px] px-2 -mx-2; }` jen pod `@media (pointer: coarse)`; hamburgeru `p-3`; stránkování `py-2.5 text-sm` na `<sm`.
- Riziko změny pro stávající uživatele: none
- Effort: S

### RWD-11 — Aplikace nemá ikonu pro plochu telefonu ani `theme-color`
- Severity: P3
- Status vs 2026-10-03: new
- Evidence: `base.html:13` má jen `favicon.svg`; `app/static/` neobsahuje PNG ikonu ani manifest; `theme-color` je jen ve `www/www_base.html:13`.
- Dopad: „Přidat na plochu“ na dílenském telefonu / tabletu vytvoří zástupce s náhledem stránky místo loga; lišta prohlížeče nemá barvu značky.
- Návrh: přidat `apple-touch-icon` 180×180 PNG a `manifest.webmanifest` (name, short_name, icons 192/512, `display: browser`, `start_url: /app`) do `app/static/`, odkázat z `base.html`; `theme-color` dvakrát s `media="(prefers-color-scheme: …)"` (`#ffffff` / `#0f172a`).
- Riziko změny pro stávající uživatele: none
- Effort: S

### RWD-12 — Přehled: tři velké dlaždice před „Vyžaduje akci“, osiřelá dlaždice na tabletu
- Severity: P3
- Status vs 2026-10-03: new
- Evidence: `app-dashboard-375.png` — tři statistické dlaždice přes celou šířku (≈ 330 px) odsouvají pracovní frontu „Vyžaduje akci“ pod polovinu první obrazovky. `app-dashboard-768.png` — mřížka `sm:grid-cols-2 lg:grid-cols-3` (`dashboard/index.html:76`) nechá třetí dlaždici samotnou na druhém řádku; u zákazníka (2 dlaždice) zůstává na `lg` třetí sloupec prázdný (plyne z mřížky).
- Dopad: kosmetika, ale Přehled je první obrazovka po přihlášení.
- Návrh: `dashboard/index.html:76` → `grid-cols-3 gap-2 sm:gap-4` s kompaktní dlaždicí na `<sm` (číslo + popisek, ikona `hidden sm:flex`, `p-3 sm:p-5`); pro zákazníka `grid-cols-2`. Pořadí sekcí beze změny.
- Riziko změny pro stávající uživatele: none
- Effort: S

### UX-4 — Nativní prvky (výběr data, tlačítko souboru, posuvníky) neladí s ručně zvoleným tématem
- Severity: P3
- Status vs 2026-10-03: new
- Evidence: `base.html:11` — `<meta name="color-scheme" content="light dark">` se řídí systémem, ne třídou `.dark`, kterou přepíná `theme-init.js`. `app-order-detail-375-dark.png`: tlačítko „Vybrat soubor“ je světle šedé v tmavé stránce.
- Dopad: kdo má systém světlý a aplikaci přepnutou na tmavou (nebo naopak), vidí světlé kalendáře, rozbalovací seznamy a posuvníky.
- Návrh: v `input.css`: `html { color-scheme: light; } html.dark { color-scheme: dark; }` a meta tag odstranit.
- Riziko změny pro stávající uživatele: none
- Effort: S

### UX-5 — Štítek stavu a číslo zakázky se lámou na dva řádky
- Severity: P3
- Status vs 2026-10-03: new
- Evidence: `orders/_status_badge.html:25` nemá `whitespace-nowrap` → `app-customer-detail-375.png` „Ve / výrobě“ jako deformovaná pilulka. Číslo zakázky (`font-mono`, bez `whitespace-nowrap` / `shrink-0`) se láme „2026- / 000140“: `dashboard/index.html:243` (`app-dashboard-375.png`, `client-dashboard-375.png`), `orders/list.html:155` (`app-orders-1280.png`).
- Dopad: kosmetika na nejčastěji čtených údajích.
- Návrh: `whitespace-nowrap` do `_status_badge.html`; číslu zakázky `whitespace-nowrap shrink-0` na všech třech místech (ideálně makro `order_number(order)`).
- Riziko změny pro stávající uživatele: none
- Effort: S

### UX-6 — Profil: karty „Změna hesla“ a „Vaše data (GDPR)“ jsou na sobě nalepené
- Severity: P3
- Status vs 2026-10-03: new
- Evidence: `admin/profile.html:69` nemá `mb-6` a `:105` nemá `mt-6` (v `me/profile.html:105` `mt-6` je). `app-profile-375.png`, y ≈ 1600 px.
- Dopad: kosmetika.
- Návrh: doplnit `mb-6` na `admin/profile.html:69`; obě profilové šablony jsou téměř shodné — sloučit společné sekce do `_profile_sections.html`.
- Riziko změny pro stávající uživatele: none
- Effort: S

### UX-7 — Pole jen s placeholderem: pozvánky a přidání položky
- Severity: P3
- Status vs 2026-10-03: persisted (UX-18) — částečně opraveno přes `aria-label`
- Evidence: `admin/users.html:103-112` — e-mail, jméno a role bez `<label>` i bez `aria-label`; `customers/detail.html:249-260` — e-mail a jméno bez popisku. Formulář „Přidat položku“ (`orders/detail.html:554-572`) má `aria-label`, ale vizuálně jen placeholdery: na telefonu pět polí pod sebou, po vyplnění není poznat, které je množství a které cena (`app-order-detail-375.png`).
- Dopad: čtečky obrazovky u pozvánek; u položek orientace po vyplnění.
- Návrh: pozvánkám doplnit `<label class="sr-only">` (vzor `me/team.html:49-52`). U přidání položky na `<sm` zobrazit malé popisky nad poli (stejný styl jako mini-popisky v `_item_row.html:52`).
- Riziko změny pro stávající uživatele: none
- Effort: S

### UX-8 — Mikro-copy: „workspace“, „okomentoval/a“, e-mail místo jména v auditu
- Severity: P3
- Status vs 2026-10-03: persisted (UX-21)
- Evidence: přihlašovací stránka zákazníka: „Přihlášení do workspace CNC Dílna Vzorová s.r.o.“ (`auth/login.html:14`, cs katalog ř. 3676-3677; `app-login-375.png`). Feed: „okomentoval/a“, „změnil/a stav“ (cs katalog ř. 2396-2397). Auditní log uvádí u přihlášení e-mail, u ostatních akcí jméno (`app-audit-375.png`).
- Dopad: první obrazovka, kterou zákazník dodavatele vidí, má anglicismus; lomené tvary působí strojově.
- Návrh: jen překlady v `app/locale/cs/…/messages.po`: „Přihlášení do portálu“; feed bezrodě — „komentář k“, „změna stavu“, „nový soubor u“ (pořadí „Jméno · komentář k 2026-000139“). Msgid ani pojmy sekcí se nemění.
- Riziko změny pro stávající uživatele: none
- Effort: S

### UX-9 — Rozbalovací nabídky v hlavičce se nezavřou kliknutím vedle ani klávesou Esc
- Severity: P3
- Status vs 2026-10-03: new
- Evidence: `app_base.html:115,153` — `<details data-nav-dropdown>`; atribut není nikde v JS obsloužen (`grep nav-dropdown app/static/js` → nic).
- Dopad: nabídka „Správa“ zůstane otevřená přes obsah, dokud uživatel znovu neklikne přesně na ni; dvě nabídky mohou být otevřené zároveň.
- Návrh: v `app.js` delegovaný `click` (zavřít všechny `[data-nav-dropdown][open]`, do kterých se nekliklo) a `keydown` Escape (zavřít a vrátit fokus na `<summary>`).
- Riziko změny pro stávající uživatele: none
- Effort: S

### UX-10 — Šedý pomocný text má kontrast pod 4,5 : 1
- Severity: P3
- Status vs 2026-10-03: new
- Evidence: `text-slate-400` na bílé (≈ 2,6 : 1) pro čas v aktivitě (`dashboard/index.html:210`), „Nepřiřazeno“ (`orders/list.html:196`), „(sdílené)“ (`products/list.html:38`); patička `text-gray-400` (`base.html:145`); mini-popisky 10 px `text-slate-400` (`orders/_item_row.html:52`).
- Dopad: špatně čitelné na telefonu na světle (dílna, venku) a pro starší uživatele.
- Návrh: pro text nesoucí informaci použít `text-slate-500` (světlý režim) / `dark:text-slate-400`; `slate-400` nechat jen pro placeholdery a ikony. Mini-popisky 11 px.
- Riziko změny pro stávající uživatele: none
- Effort: S

### SEC-1 — Allow-list příloh jde obejít deklarací `application/octet-stream`
- Severity: P3
- Status vs 2026-10-03: new
- Evidence: `app/services/attachment_service.py:99-109` kontroluje jen `content_type` poslaný klientem a `application/octet-stream` je povolený (`:36`); přípona se používá jen pro určení druhu (`:40-48`), obsah se nečte. Komentář na `:99-103` tvrdí, že kontrola brání nahrání spustitelných souborů a archivů — nebrání. Ověřeno čtením kódu, ne POSTem. Zmírnění existuje: stažení je vynucené jako příloha (`app/storage/s3.py:307-308`) a platí `nosniff`.
- Dopad: přihlášený kontakt zákazníka může přes důvěryhodný portál dodavateli podstrčit libovolný soubor (.exe, .html, makro dokument); XSS to není, sociální inženýrství ano.
- Návrh: allow-list podle přípony (viz BIZ-2); `octet-stream` přijmout jen s CAD příponou. U PDF/obrázků levná kontrola prvních bajtů (`%PDF`, PNG/JPEG/WebP signatura).
- Riziko změny pro stávající uživatele: none
- Effort: S

### SEC-2 — Text flash zprávy jde podvrhnout odkazem a zůstává v adrese
- Severity: P3
- Status vs 2026-10-03: new
- Evidence: `app/routers/orders.py:280-281` (a ostatní routery) předávají `notice` / `error` z query parametrů do `_flash.html`; hodnota je escapovaná (žádné XSS), ale libovolná. Přihlašovací stránka je v pořádku — `curl 'http://demo.localhost:8000/auth/login?error=…'` nic nevypíše. Po zobrazení zůstává `?notice=…` v URL: reload nebo sdílený odkaz hlášku ukáže znovu.
- Dopad: přihlášenému uživateli lze poslat odkaz, který v důvěryhodném rozhraní zobrazí cizí text (např. „Platba selhala, volejte …“). Nízké riziko; častější je nevinná varianta — „Zakázka odeslána“ po obnovení stránky.
- Návrh: v `app.js` po načtení odstranit `notice` a `error` z adresy přes `history.replaceState` (konvence §9 zůstává). Délku flash textu v šabloně omezit (`|truncate(300)`).
- Riziko změny pro stávající uživatele: none
- Effort: S

### SEC-3 — CSP stále povoluje `style-src 'unsafe-inline'`, přitom ho potřebují jen dva bloky
- Severity: P3
- Status vs 2026-10-03: new
- Evidence: hlavička na produkci (`curl -I https://assoluto.eu/`): `style-src 'self' 'unsafe-inline'`. V šablonách jsou jen 2 bloky `<style>` (`base.html:26-34`, `www/dpa.html:32`) a 4 atributy `style="…"`; navíc htmx vkládá vlastní `<style>` pro indikátor.
- Dopad: obrana do hloubky — s `unsafe-inline` by případná injekce HTML mohla stylováním překrýt rozhraní.
- Návrh: přesunout oba bloky a `.htmx-indicator` do `input.css`, nastavit `<meta name="htmx-config" content='{"includeIndicatorStyles":false}'>`, 4 inline styly nahradit třídami, pak v `app/security/headers.py` `'unsafe-inline'` odebrat. Ověřit paletu, autosave indikátor a `/dpa` tisk.
- Riziko změny pro stávající uživatele: low
- Effort: M

### BIZ-3 — Ukázka aplikace na homepage používá jiné pojmy než aplikace
- Severity: P3
- Status vs 2026-10-03: persisted (UX-03 / UX-10) — částečně
- Evidence: `www/_hero_mock.html:42,79-82` + cs katalog ř. 5649-5674: v maketě „Sklad“, stavy „OCENĚNO“ a „HOTOVO“, čísla „ORD-0142“ a levý postranní panel. V aplikaci „Materiál zákazníka“, „Naceněno“, „Připraveno“, čísla „2026-000142“ a horní navigace (`www-home-768.png` vs. `app-orders-1280.png`).
- Dopad: zájemce po registraci vidí jiné názvy a jiné rozvržení, než mu web ukázal.
- Návrh: v cs/de katalogu sjednotit překlady makety s aplikací („Materiál zákazníka“, „NACENĚNO“, „PŘIPRAVENO“) a čísla na formát `2026-000142`. Rozvržení makety ponechat (ilustrace).
- Riziko změny pro stávající uživatele: none
- Effort: S

### BIZ-4 — Seznam zakázek ukazuje jen slíbený termín; požadovaný termín zákazníka v něm není
- Severity: P3
- Status vs 2026-10-03: new
- Evidence: `orders/list.html:176-178,203-210` vypisuje jen `promised_delivery_at`; u zakázek ve stavu Koncept / Odesláno je vždy „—“ (`app-orders-375.png`, prvních šest řádků), i když zákazník termín požadoval (`requested_delivery_at`, vidět až v detailu, `orders/detail.html:262-265`).
- Dopad: kdo naceňuje došlé poptávky, nevidí v seznamu, která spěchá, a musí každou otevřít.
- Návrh: když slíbený termín chybí a požadovaný existuje, vypsat ho tlumeně s příponou „(požad.)“; řazení a význam sloupce se nemění.
- Riziko změny pro stávající uživatele: low
- Effort: S

### ANA-6 — Po vypršení přihlášení skončí odeslání formuláře na stránce 405 a text je pryč
- Severity: P3
- Status vs 2026-10-03: new
- Evidence: `app/main.py:501-511` — při 401 se do `?next=` uloží `request.url.path` bez ohledu na metodu; po přihlášení tedy následuje GET na cestu, která umí jen POST. Ověřen druhý krok: `curl -H 'Accept: text/html' http://demo.localhost:8000/app/orders/<uuid>/comments` → `405` (JSON). První krok `unverified` (vyžadoval by POST). Session platí 14 dní (`app/security/session.py:19`).
- Dopad: uživatel napíše dlouhý komentář v tabu otevřeném dva týdny, odešle, přihlásí se a uvidí `{"detail":"Method Not Allowed"}`; komentář je ztracen. Vzácné, ale nepříjemné.
- Návrh: pro ne-GET požadavky ukládat do `next` cestu z `Referer` (stejný origin, přes `_safe_next_path`), jinak `/app`; na přihlašovací stránce flash „Přihlášení vypršelo, odešlete prosím formulář znovu.“
- Riziko změny pro stávající uživatele: none
- Effort: S

### ARCH-2 — Popisky a barvy stavů zakázky jsou na čtyřech místech
- Severity: P3
- Status vs 2026-10-03: new
- Evidence: `orders/_status_badge.html:14-24`, `orders/detail.html:761-771` (`_from_labels`), `_audit_labels.html` (`status_labels`), `app/routers/orders.py` (`STATUS_LABELS`). Podobně navigace: `base.html:112` renderuje `self.nav()` podruhé pro mobil, takže desktopové třídy řídí i mobilní vzhled (příčina RWD-4).
- Dopad: nový stav nebo přejmenování = čtyři úpravy, jedna se zapomene (už se stalo — komentář v `detail.html:758-760`).
- Návrh: jediný zdroj v `_audit_labels.html` (už se importuje jako modul); `_status_badge.html` a `detail.html` z něj importovat `status_labels`.
- Riziko změny pro stávající uživatele: none
- Effort: S

### ARCH-3 — Katalog a Materiál zákazníka se načítají celé, bez hledání a stránkování
- Severity: P3
- Status vs 2026-10-03: new
- Evidence: `app/services/product_service.py:40-45` — `list_products` vrací všechny aktivní produkty; `products/list.html` a `assets/list.html` nemají filtr ani stránkování (seznam zakázek ano). Hledání v katalogu existuje jen uvnitř zakázky (`orders/detail.html:508-525`).
- Dopad: dnes desítky položek — bez problému. Při stovkách SKU bude stránka dlouhá (na telefonu už teď 2296 px) a bez vyhledání.
- Návrh: do obou seznamů přidat jedno pole „SKU nebo název…“ (GET, `data-no-busy`, stejný vzhled jako filtr zakázek) a stránkování po 50 s vyčleněným `_pagination.html` ze `orders/list.html:259-282`.
- Riziko změny pro stávající uživatele: low
- Effort: M

### ARCH-4 — Žádný test nehlídá, že stránky nepřetékají do šířky
- Severity: P3
- Status vs 2026-10-03: new
- Evidence: RWD-1 je v produkci a nezachytil ho žádný test ani CI; v `tests/` není prohlížečová kontrola rozvržení.
- Dopad: další položka v navigaci nebo delší německý překlad rozbije tablet znovu a nikdo si nevšimne.
- Návrh: malý smoke test (Playwright se systémovým Chrome a zapnutým sandboxem — `channel="chrome", chromium_sandbox=True`), mimo výchozí běh pytestu: pro ~10 klíčových stránek × šířky 375 / 768 / 1024 / 1280 ověřit `document.documentElement.scrollWidth <= window.innerWidth` a výšku hlavičky ≤ 60 px, ve všech třech jazycích. Stejný skript může generovat screenshoty pro další review.
- Riziko změny pro stávající uživatele: none
- Effort: M

---

## Koncept pro zařízení

Informační architektura, pořadí sekcí, názvy ani umístění tlačítek se nemění. Mění se **kdy** se přepíná rozvržení a **kde** se definuje vzhled.

**Breakpointy (jedna tabulka pro celý produkt)**

| Pásmo | Šířka | Navigace | Seznamy | Detail zakázky |
|---|---|---|---|---|
| Telefon | < 640 | hamburger + lupa | karty | jeden sloupec, položky ve dvou řádcích |
| Tablet | 640–1023 | hamburger + lupa | karty (víc údajů na řádku) | jeden sloupec, tabulka položek |
| Notebook | 1024–1535 | řádková, kompaktní | tabulka | jeden sloupec |
| Monitor | ≥ 1536 | řádková, plná | tabulka, širší kontejner | volitelně dva sloupce |

Dnes se vše láme na `md` (768), kde na řádkovou navigaci ani devítisloupcovou tabulku není místo. Posun hranice na `lg` je nejlevnější a největší změna.

**Navigace.** Do 1023 px zásuvka: stejné položky ve stejném pořadí, řádky 44 px, „Správa“ a účet rozepsané pod sebou (ne plovoucí nabídky), dole jazyky + téma, zásuvka se sama posouvá. V hlavičce přibude lupa (hledání dnes existuje jen na klávesnici). Aktivní sekce je zvýrazněná na všech šířkách.

**Tabulky → karty.** Jeden vzor, který už funguje v seznamu zakázek: první buňka nese kartu, ostatní sloupce se objeví od `lg`. Použít ho pro katalog, materiál, tým a audit. Karta má vždy stejnou stavbu: identifikátor + stav nahoře, název, pod tím šedý řádek s doplňky. Čísla, částky a data se nikdy nelámou.

**Formuláře.** Na dotykových zařízeních písmo 16 px a výška 44 px (jedno pravidlo v CSS), `inputmode="decimal"` pro množství a ceny, viditelné popisky místo placeholderů. Tlačítka zůstávají tam, kde jsou.

**Detail zakázky.** Pořadí sekcí beze změny. Telefon: stepper se sám posune na aktuální krok a nad ním je „Krok 5 z 8 · Ve výrobě“; akce v hlavičce jako jeden řádek stejně širokých tlačítek. Monitor ≥ 1536 px (volitelné, až po ostatním): pravý sloupec 22rem s kartami Odpovídá, částka, termíny a Historie stavů; hlavní sloupec Stav → Položky → Přílohy → Komentáře. Nic nemizí, jen se zkrátí stránka.

**Akční lišty.** Lišta hromadných akcí respektuje `safe-area-inset-bottom`, na telefonu má dva řádky a stránka pod ní dostane odsazení.

**Šířka obsahu.** Formuláře a profil `max-w-2xl` (jako dnes). Detail a Přehled `max-w-6xl`. Seznamy `max-w-6xl 2xl:max-w-[96rem]`. Marketing: pozadí sekcí na plnou šířku, obsah `max-w-6xl`.

**Typografie a rozestupy.** H1 `text-xl` na telefonu / `text-2xl` od `sm`; nadpis karty `text-base font-semibold`; text 14 px, pomocný 12 px (nejméně 11 px), čísla `tabular-nums`. Karty `p-4` na telefonu / `p-5` od `sm`, mezera mezi kartami `gap-4` / `gap-6`, okraj stránky `px-4` / `px-6`. Jeden poloměr (`rounded-lg`), jedna šedá (`slate`), jedna modrá (`brand`).

**Co změnit, aby se to propsalo všude**

1. `app/static/css/input.css` — dnes prázdný:
   - základ: `color-scheme` podle `.dark`, `tabular-nums` pro `.num`, pravidlo pro `pointer: coarse` (16 px / 44 px), `@media print`;
   - `@layer components`: `.btn` + varianty, `.link-action`, `.input`, `.card`, `.badge`, `.page-header`, `.table-list` (karta v první buňce, sloupce od `lg`), `.scroll-fade-x`.
2. `base.html` — breakpoint navigace `md` → `lg`, blok `main_class`, lupa, `viewport-fit=cover`, ikony / manifest.
3. Nové sdílené partialy: `_nav_links.html` (desktop / mobil), `_page_header.html` (drobečky + H1 + akce — dnes 12 šablon používá drobečky a 6 stránek aplikace šipku „← Přehled“), `_pagination.html`, `_empty_state.html`.
4. `orders/_status_badge.html` a makro `order_number` — jediné místo pro štítek a číslo.
5. Pojistka: smoke test z ARCH-4 a vždy čerstvý build CSS (ARCH-1).

Pořadí zavádění: (1) RWD-1 + pravidla v `input.css` — bez zásahu do šablon opraví tablet, zoom na iOS, tisk a tmavé nativní prvky; (2) seznamy na vzor karet; (3) mobilní zásuvka a lupa; (4) postupné sjednocení komponent.
