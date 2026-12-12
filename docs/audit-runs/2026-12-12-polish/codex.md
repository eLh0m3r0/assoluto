# Assoluto · Codex · 12. 12. 2026

- **40 aktivních nálezů ve všech šesti rolích** u revize `bef382f`. Čtyři mají prioritu P1, 32 P2 a čtyři P3. Znovu jsem prověřil všech 25 původních nálezů RWD a UX. Po stažení ARCH-1 a RWD-10 a doplnění RWD-15 a UX-12 připadá na RWD a UX celkem 26 aktivních nálezů.
- **Nejdřív ochránit práci na zakázce.** Při opravě termínu může formulář zaměnit archivovaného zákazníka. Export opomíjí pracovní frontu, příliš dlouhé texty narazí na databázi a konflikt při ukládání položky se nemusí ukázat.
- **Po sestavení CSS** jsou sloupce i ceny položek vidět. Patnáct tmavých snímků týmu a kontaktu při 1280 px je shodných s `shots/app-login-1280-dark.png`. Pro tyto stránky používám světlé snímky a tmavé při 375 px. Bez přihlášení, zápisových požadavků a běhu testů. `unverified` označuje neověřenou část.
- **Největší přínos pro dílnu** má horní menu, které se vejde i na tablet, a čitelné řádky s celou částkou, termínem a dostatečnou plochou pro dotyk. Přehledy mají ukázat číslo zakázky a výsledek události na první pohled.
- **Zachovat současné ovládání.** Návrhy ponechávají pořadí sekcí, názvy, pozice akcí, pravidla stavů, rozesílání i účtování. Nevyžadují migraci. Proti [říjnovému přehledu](../2026-10-03-full/findings.md) a [opravám](../2026-10-03-full/FIXES.md) zůstávají čtyři dílčí nálezy UX.

## P1

### BIZ-1 — Při opravě termínu zakázky archivované firmy se může změnit zákazník.
- Severity: P1
- Status vs 2026-10-03: new
- Evidence: `app/services/customer_service.py:20–25,134–143` ponechá zakázky, ale vrací jen aktivní firmy. `app/routers/orders.py:1834–1836,1861–1863` předá tuto nabídku i pro archivovaného vlastníka. V `app/templates/orders/edit.html:25–34` pak žádná volba neodpovídá. Pokud existují aktivní firmy, prohlížeč předvybere první z nich. `app/routers/orders.py:1911–1929` převezme vybrané ID a `app/services/order_service.py:1415,1446–1458` v konceptu a odeslané zakázce změnu uloží.
- Dopad: Pracovník upraví jen datum a může omylem přiřadit zakázku jiné firmě v témže portálu. Skutečný incident je `unverified`.
- Návrh: Do nabídky při editaci doplnit současnou archivovanou firmu jako vybranou volbu s označením „archivováno“, stejný název ukázat i v režimu čtení. V běžných výběrech dál nabízet jen aktivní firmy. Ověřit, že uložení samotného data zachová `customer_id` i po chybě formuláře. V seznamu načíst chybějící názvy firem dávkově po vzoru neaktivních pracovníků v `app/routers/orders.py:205–225`.
- Riziko změny pro stávající uživatele: low
- Effort: M (≤ 1 den)

### ANA-1 — Export z pracovní fronty může zahrnout i zakázky mimo ni.
- Severity: P1
- Status vs 2026-10-03: new
- Evidence: `app/routers/dashboard.py:111–118` odkazuje na `queue`. Seznam ji aplikuje v `app/routers/orders.py:178–197` a odkazy ji předávají v `app/templates/orders/list.html:9–23`. CSV v `app/routers/orders.py:428–437` ani XML v `app/routers/exports.py:112–121` a `app/services/accounting_export.py:566–577` ji do dotazu neposílají.
- Dopad: Vedoucí nad jedinou zakázkou „Po termínu“ ze `shots/app-dashboard-375.png` může dostat celý seznam CSV. U POHODY může místo průniku s frontou stáhnout všechny zakázky ve výchozích stavech.
- Návrh: Sdílet validaci `queue` a volání `build_orders_query` se stejnou zónou a `stale_quote_days`. Zachovat oprávnění, RLS i výchozí omezení stavů XML. Porovnat čísla v exportu se všemi stránkami fronty, u XML jen s přípustným průnikem. Při návratu z chyby XML předat i ověřený název fronty přes `app/routers/exports.py:124–127` a `app/templates/admin/exports.html:20–21`.
- Riziko změny pro stávající uživatele: low
- Effort: M (≤ 1 den)

### ANA-2 — Dlouhý název zakázky nebo popis položky narazí až na limit databáze.
- Severity: P1
- Status vs 2026-10-03: new
- Evidence: `app/templates/orders/form.html:18–20` a `app/templates/orders/detail.html:570–572` nemají `maxlength`. `app/services/order_service.py:505–507,535–547,635–639,673–681` posílá neprázdné texty až do `flush`. `migrations/versions/0004_orders.py:40,119` omezuje délky na 255 a 2 000 znaků. Editace už název omezuje v `app/templates/orders/edit.html:18`.
- Dopad: Po vložení specifikace z e-mailu se zápis nevejde do sloupce. Práce se neuloží a uživatel nedostane vysvětlení u pole. Konkrétní chybová stránka je `unverified`.
- Návrh: Sjednotit limity v HTML a ve službě před zápisem, hlásit překročení u pole a zachovat rozepsané hodnoty. U vloženého dlouhého textu varovat před zkrácením. Ověřit hranice 255/256 a 2 000/2 001.
- Riziko změny pro stávající uživatele: low
- Effort: M (≤ 1 den)

### UX-1 — Při střetu úprav zůstane chybové hlášení položky skryté.
- Severity: P1
- Status vs 2026-10-03: new
- Evidence: `app/routers/orders.py:1343–1346,1369–1384` vrací pro již neupravitelnou zakázku řádek s chybou a HTTP 409. `app/static/vendor/htmx.min.js:6` má pro `[45]..` nastaveno `swap:false`. `app/templates/orders/_item_row.html:26–33,44–49` počítá s výměnou řádku, `app/static/js/app.js:25–33` řeší u HTMX jen CSRF. `tests/test_orders_item_autosave.py:201–223` ověřuje HTTP odpověď. Výsledek výměny v prohlížeči nepokrývá. `shots/app-order-detail-375.png` ukazuje editovatelné položky bez chyby. Zobrazení po 409 v prohlížeči je `unverified`.
- Dopad: Zákazník se starším otevřeným konceptem může dál vidět napsané množství, přestože server změnu odmítl. Hrozí ztráta práce při odchodu ze stránky.
- Návrh: Jen pro `.item-row` zachytit 409, ponechat rozepsanou hodnotu a oznámit „Neuloženo, stav zakázky se změnil“ přes `role="alert"` s odkazem na obnovení. Při výpadku spojení uvést skutečný důvod zvlášť. Globální pravidla HTMX zachovat.
- Riziko změny pro stávající uživatele: low
- Effort: M (≤ 1 den)

## P2

### RWD-1 — Při šířce 768 px přesahuje horní navigace týmu o 239 px.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `shots/app-orders-768.png` i `shots/app-sla-768.png` mají šířku 1 007 px. Hlavní obsah končí na x=744, uživatel a jazyky pokračují doprava. `shots/client-orders-768.png` má 768 px. `app/templates/base.html:41–61,108–112` přepíná na jediný řádek už při `md`. Na `shots/www-home-768.png` se lámou i „Vlastní hosting“ a „Přihlásit se“. Na `shots/app-orders-1280.png` se celý řádek vejde.
- Dopad: Na výšku musí pracovník posunout celou stránku, aby dosáhl na účet. Další místo může zabrat přepínač portálů v `app/templates/app_base.html:141–148`.
- Návrh: Použít stávající horní menu až do 1 280 px pro tým a do 1 024 px pro web. U kontaktu ponechat řádek tam, kde se vejde. Při delším jménu či překladu měřit místo pro celou navigaci a vrátit stejné menu. Ověřit i variantu s demem.
- Riziko změny pro stávající uživatele: low
- Effort: M (≤ 1 den)

### RWD-2 — Rozbalené menu na nízké obrazovce nemá vlastní posuv.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `app/templates/base.html:41,50–52,109–127` drží otevřený panel v přichyceném záhlaví bez omezení výšky. Podnabídky v `app/templates/app_base.html:115–123,153–165` jsou absolutně umístěné i při volání `self.nav()`. Tlačítko hlásí `aria-controls="site-nav"`, skript přitom přepíná `mobile-nav` v `app/static/js/app.js:39–46`. Na `shots/app-orders-375.png` je vidět jen zavřený spouštěč o výšce 36 px.
- Dopad: Na telefonu na šířku se účet, odhlášení nebo jazyk mohou dostat mimo dostupnou výšku. Dosažitelnost poslední volby v této orientaci je `unverified`.
- Návrh: Navázat tlačítko na `mobile-nav`, panel omezit na `calc(100dvh - 3.5rem)` s vnitřním posuvem a spodním bezpečným okrajem. V panelu rozbalovat `details` v toku stránky. Escape vrátí fokus na spouštěč.
- Riziko změny pro stávající uživatele: low
- Effort: M (≤ 1 den)

### RWD-3 — Z mobilních zakázek zmizí řazení podle termínu i odpovědná osoba.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `shots/app-orders-375.png` zobrazuje v záhlaví pouze „Název“. V `app/templates/orders/list.html:126–134,163–179,191–199` je jediný odkaz na řazení i jméno pracovníka ve skrytých sloupcích. Karta přebírá jen datum. Totéž záhlaví má `shots/client-orders-375.png`. Tým u 2026-000134 vidí 51 050 Kč a termín 30.12.2026, jméno Lenka Dvořáková až na `shots/app-orders-1280.png`.
- Dopad: Vedoucí s telefonem nevidí, kdo řeší nejbližší dodávku, a nemůže si zakázky seřadit podle termínu.
- Návrh: V témže záhlaví karet zpřístupnit „Termín“ se stejným `sort_qs`, směrem a popisem pro čtečku. Do metadat karty týmu doplnit `assignee_by_id`. Kontaktům zachovat jejich sadu údajů.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### RWD-4 — Klepnutí těsně vedle výběru otevře jinou obrazovku.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `shots/app-orders-375.png` a `app/templates/orders/list.html:108–112,142–150` ukazují zaškrtávací políčko 16 × 16 px uprostřed větší buňky. `app/static/js/app.js:68–77` při zásahu buňky přejde na detail, zatímco `label` už z navigace vylučuje. Stejný rozměr je na `shots/app-orders-375-dark.png`. Reakce na zásah okolí vyplývá ze skriptu.
- Dopad: Při výběru několika zakázek stačí na telefonu minout malý čtvereček a pracovník opustí seznam.
- Návrh: Pro výběr řádku i celé stránky vyhradit 44 × 44 px pomocí obalujícího `label`. Odstranit okolní mrtvou plochu v buňce. Zachovat jeden vstup, `aria-label` s číslem a stávající `data-bulk-*`.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### RWD-5 — Pevná lišta výběru nemá v seznamu vyhrazené místo.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `app/templates/orders/list.html:225–255,259–281` umisťuje zalamovací lištu přes spodní okraj, za tabulkou následuje stránkování. `app/static/js/app.js:281–301` jen přepíná viditelnost a počet. Při jediné stránce se stránkování vůbec nevykreslí. `shots/app-orders-375.png` bez výběru má pod tlačítkem Další jen asi 72 px do konce stránky (y≈2703 z 2775).
- Dopad: U posledních záznamů může víceřádková lišta překrýt výběr nebo Další. Přesná výška otevřené lišty je `unverified`.
- Návrh: Měřit viditelnou lištu pomocí `ResizeObserver`, stejnou výšku rezervovat pod seznamem i pro `scroll-padding-bottom`. Přičíst `env(safe-area-inset-bottom)` jen jednou. Ověřit poslední řádek i po otočení.
- Riziko změny pro stávající uživatele: low
- Effort: M (≤ 1 den)

### RWD-6 — Na telefonu jsou stav materiálu a cena produktu mimo první pohled.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `shots/app-assets-375.png` řeže sloupec Stav u hodnoty „2 758 kg“, `shots/app-products-375.png` končí zákazníkem. Na `shots/app-assets-768.png` a `shots/app-products-768.png` jsou vidět i lokalita, cena a jednotka. Šablony `app/templates/assets/list.html:20–49` a `app/templates/products/list.html:17–53` mají stále stejný řádek. U CNC-FREZ je cena 980 Kč vidět až na širším snímku. U materiálu se tam jednotka kg zalomí pod číslo.
- Dopad: Ve skladu je k ověření množství nutný boční posun, při němž zmizí kód. V katalogu je obdobně oddělená cena od produktu.
- Návrh: Pod 768 px skládat buňky jednoho záznamu do karty. Zachovat pořadí kód, název, zákazník, stav s jednotkou a lokalita, u produktu cenu s jednotkou a Upravit. Kód i částku držet pohromadě, dlouhý název zalomit.
- Riziko změny pro stávající uživatele: low
- Effort: M (≤ 1 den)

### RWD-7 — Na telefonu v tabulkách správy zůstane jméno v záběru, akce už ne.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `shots/app-users-375.png` končí u role a `shots/app-audit-375.png` po datu a autorovi. Zbytek je až vpravo v `app/templates/admin/users.html:30–81` a `app/templates/admin/audit.html:121–186`. Na `shots/client-team-375.png` se jméno, e-mail i stav už vejdou. `shots/app-users-768.png` už ukazuje úpravu i deaktivaci. Na `shots/app-audit-768.png` se ještě ořezává entita a změny zůstávají mimo záběr.
- Dopad: Pro kontrolu deaktivace či změny správce posouvá tabulku tam a zpět a přiřazuje událost k autorovi podle výšky řádku.
- Návrh: Převzít kompozici Můj tým. Pod jménem a rolí nechat stav a celou skupinu původních akcí. V auditu pod časem a autorem uvést akci, entitu a změny. Technické detaily ponechat ve stejném `details`.
- Riziko změny pro stávající uživatele: low
- Effort: M (≤ 1 den)

### RWD-8 — V poslední aktivitě se ořízne právě číslo hledané zakázky.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: Na `shots/client-dashboard-375.png` končí několik komentářů stejně „2026-…“. Na `shots/app-dashboard-375.png` mizí i cíl změny stavu. `app/templates/dashboard/index.html:181–209` aplikuje `truncate` na celý odstavec včetně odkazu a změny. Například u změny od Tomáše Kučery je vidět jen začátek čísla „2026-000…“.
- Dopad: Zákazník s více současnými zakázkami nepozná, kterou zprávu otevřít. Pro klepnutí zbývá jen malý viditelný kus odkazu.
- Návrh: Na úzké kartě zalomit pod jméno a sloveso celé číslo s novým stavem. Zkracovat pouze doplňkový název souboru. Číslo nechat jako odkaz s viditelným fokusem.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### RWD-9 — Stavová osa na telefonu nehlídá viditelnost aktuálního kroku.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `shots/app-order-detail-375.png` i `shots/client-order-detail-375-dark.png` ukazují čtyři celé z osmi kroků. `app/templates/orders/detail.html:323–343` vytváří posuvnou osu o minimu 34 rem a správně značí `aria-current="step"`, ale poloha posuvu na něj nereaguje. Pátý krok je vidět jen jako „Ve vý…“. Na `shots/client-order-detail-768.png` se vejde všech osm. Snímky zachycují Koncept, pozdější aktivní stav je `unverified`.
- Dopad: U zakázky ve výrobě nebo připravené k expedici může pracovník hledat aktuální bod stranou. Záhlaví se štítkem mezitím zůstalo výš na stránce.
- Návrh: Při prvním vykreslení úzké osy nastavit pouze její `scrollLeft` tak, aby byl vidět aktivní a následující krok. Naznačit pokračování okrajovým stínem. Nehýbat stránkou, fokusem ani zrušenou zakázkou bez aktivního kroku.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### RWD-11 — Číselná pole a malé akce na detailu jsou navržené pro myš.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `app/templates/orders/_item_row.html:54–69` má číselné vstupy s `text-sm py-1` bez `inputmode`. `app/templates/orders/detail.html:133–151,554–565` používá obdobně malé akce i vstupy. Na `shots/app-order-detail-375.png` měří tlačítka u titulku zhruba 30 px na výšku. U první položky mají pole množství a ceny přibližně 66 × 30 a 97 × 30 px. Na `shots/client-order-detail-375-dark.png` je vstup množství obdobně nízký.
- Dopad: V dílně je těžké trefit PDF i řádek s cenou. Nabídka desetinné klávesnice závisí na zařízení.
- Návrh: Na dotykových zařízeních použít písmo 16 px v polích, výšku alespoň 44 px a `inputmode="decimal"`. Zachovat `type="number"`, minima i rozdílné `step`. U množství zmenšit levé odsazení z `max-sm:pl-10` na `max-sm:pl-4`, aby větší písmo mělo prostor. Ověřit české zadání 1234,125 a 32,50 včetně následného uložení.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### RWD-12 — Na kartě zákazníka se e-mail tísní mezi šipkou a deaktivací.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `shots/app-customer-detail-375.png` ukazuje u Hany Krejčí a Ondřeje Hály šipku těsně za koncovkou .com. U Lucie Markové se role láme na dva řádky. `app/templates/customers/detail.html:144–163` dovolí sekci `details` smrštit se na minimum vedle ostatních prvků.
- Dopad: Správce špatně rozliší podobné adresy a rozbalení kontaktu sousedí s citlivou akcí.
- Návrh: Na telefonu dát `details` celou první řádku, e-mailu `overflow-wrap:anywhere`, šipce pevné místo a stavu s akcemi druhý řádek v původním pořadí. Oddělit dotykové plochy.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### RWD-13 — Na telefonu zůstává u SLA v záběru nejstarší prázdná část období.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `shots/app-sla-375.png` ukazuje září a začátek října bez výsledků. Ve stejném přehledu `shots/app-sla-768.png` jsou všechna barevná pole až vpravo. `app/templates/admin/sla.html:123–145` má správně přichyceného zákazníka, ale výchozí pozice je vlevo. Na telefonu je vidět období od 07.09. do 05.10., první barevný týden začíná 19.10. a poslední 07.12.
- Dopad: Při kontrole plnění termínů vypadá panel prázdný, přestože souhrn hlásí zpoždění.
- Návrh: Při prvním otevření široké mřížky ukázat pravý okraj s posledními týdny, zachovat chronologii a zvýraznit možnost posunu doleva. Po ručním posunu nebo návratu obnovenou polohu nepřepisovat.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### RWD-14 — Na mobilním webu chybí v záběru část srovnání s ERP.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `shots/www-home-375.png` i `shots/www-home-375-dark.png` v části „Proč Assoluto“ kolem y=6 200 řežou čtvrtý sloupec včetně měsíčních nákladů. `app/templates/www/index.html:295–320` posouvá všechny čtyři sloupce spolu. Uvnitř částky Assoluta se navíc rozpadá horní hranice 2 990 Kč mezi dva řádky.
- Dopad: Zájemce při dočítání podmínek velkého ERP ztrácí název srovnávaného kritéria.
- Návrh: Pod 640 px upravit makro `compare` tak, aby každé kritérium mělo jeden blok a pod ním tři označené hodnoty ve stávajícím pořadí. Zachovat zvýraznění Assoluta a textový ekvivalent symbolů. Nad 640 px ponechat tabulku.
- Riziko změny pro stávající uživatele: low
- Effort: M (≤ 1 den)

### RWD-15 — Na tabletu se do týmového seznamu nevejde celý termín.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: Na `shots/app-orders-768.png` končí tabulka na x=744 uprostřed „TER…“. U 2026-000134 zbývá z data jen „30.1…“, sloupec Vytvořeno je vpravo mimo záběr. `shots/client-orders-768.png` ukazuje celé datum 30.12.2026 i všech šest sloupců. `app/templates/orders/list.html:103–135,155–179,191–213` přepíná obě role při `md` a posouvá tabulku uvnitř `overflow-x-auto`. Na `shots/app-orders-1280.png` a `shots/app-orders-1920.png` se vejde všech devět sloupců, číslo 2026-000140 se ale láme za pomlčkou.
- Dopad: I po opravě horní navigace musí pracovník pro kontrolu termínů posouvat tabulku a ztrácí přitom z dohledu čísla zakázek.
- Návrh: Pro tým přepnout záhlaví, buňky a metadata karet společně až při `lg`, pro kontakt ponechat `md`. Na kartách zachovat řazení a odpovědnou osobu podle RWD-3 i datum vytvoření. V tabulce snížit vodorovné odsazení a podržet číslo na jednom řádku. Ověřit šířku 1024 px s dlouhými názvy.
- Riziko změny pro stávající uživatele: low
- Effort: M (≤ 1 den)

### UX-12 — Popisky množství, jednotkové ceny a součtu na telefonu zanikají.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `shots/app-order-detail-375.png` a `shots/client-order-detail-375-dark.png` ukazují nad hodnotami 18, 32,00 a 576 Kč drobné šedé popisky. `app/templates/orders/_item_row.html:52,64,77` používá `text-[10px]`. Kontrast `slate-400` na bílé je 2,56∶1 a `slate-500` na `slate-900` přibližně 3,75∶1.
- Dopad: Na telefonu tyto popisky nahrazují záhlaví tabulky. Při kontrole nabídky je obtížnější rozlišit cenu za jednotku a cenu za celou položku.
- Návrh: Použít `text-xs text-slate-600 dark:text-slate-300`, umožnit zalomení překladu a zarovnat hodnoty pod popisky. Zachovat `sm:hidden`.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### UX-2 — Detail materiálu a produktu nelze otevřít klávesnicí z řádku.
- Severity: P2
- Status vs 2026-10-03: persisted (UX-05)
- Evidence: `app/templates/assets/list.html:34–47` a `app/templates/products/list.html:30–50` vedou na detail jen přes `data-href`. Odkaz produktu otevírá editaci. `app/static/js/app.js:68–92` řeší kliknutí včetně prostředního tlačítka. Zakázky už mají skutečný odkaz v `app/templates/orders/list.html:155–165`. Na `shots/app-assets-768.png` chybí samostatná akce, na `shots/app-products-768.png` je pouze Upravit. Dostupnost z klávesnice posuzuji podle HTML a skriptu.
- Dopad: Uživatel klávesnice přeskočí materiál úplně, u produktu se dostane jen na Upravit. Z říjnového nálezu přetrvává tato část.
- Návrh: Obalit kód nebo SKU odkazem na stejné URL s `focus-visible`. Ponechat pohodlné kliknutí na řádek i samostatnou editaci. Ověřit Tab, Enter a otevření do nové karty.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### UX-3 — Filtry a přiřazení přílohy stále postrádají popisky.
- Severity: P2
- Status vs 2026-10-03: persisted (UX-18)
- Evidence: V `app/templates/orders/list.html:45–76` chybí vazba na popisek u hledání i výběrů. V `app/templates/orders/detail.html:659–669` je bez popisku soubor i cíl. Na `shots/app-audit-375.png` vypadají obě data stejně, `app/templates/admin/audit.html:82–85` je rozlišuje jen atributem `name`. Obě data ukazují „dd.mm.rrrr“. Na `shots/app-order-detail-375.png` jsou vedle výběru souboru vidět jen aktuální hodnoty včetně „k celé zakázce“.
- Dopad: Po vyplnění hledání zmizí nápověda. Začátek a konec období musí uživatel odhadnout podle pořadí polí.
- Návrh: Doplnit `label for` s krátkým překladem. „Od“, „Do“ a „Přiřadit k“ nechat viditelné, u jednoznačných kompaktních ovladačů lze použít `sr-only`. Již popsané přidání položky a komentář ponechat.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### UX-4 — Barevná mřížka SLA skrývá význam stejně vypadajících čísel.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: Na `shots/app-sla-768.png` a `shots/app-sla-1280.png` má v týdnu 07.12. Kovovýroba Vzorová a.s. červenou jedničku a Elektro Fiktivní spol. s r.o. zelenou jedničku. `app/templates/admin/sla.html:151–163` vykreslí pouze celkový počet a rozpad v `title`. Vypočtený kontrast bílých číslic o velikosti 10 px je na `amber-400` 1,67∶1, na `emerald-500` 2,54∶1 a na `red-500` 3,76∶1.
- Dopad: Na dotykové obrazovce bez najetí myší a při horším rozlišení barev není jasné, zda je jediná zakázka včas, pozdě nebo ještě čeká.
- Návrh: Použít tmavé číslice na světlých výplních, doplnit stručnou značku výsledku s legendou a úplný rozpad do přístupného popisu. Při dotyku a zaměření klávesnicí zpřístupnit tentýž rozpad u aktivní buňky.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### UX-5 — Poznámka ke změně stavu je viditelná zákazníkovi i při vypnutí e-mailu.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `app/templates/orders/detail.html:430–454` zmiňuje viditelnost pouze v zástupném textu o e-mailu. `app/services/order_service.py:1121–1135` ukládá důvod do historie nezávisle na volbě e-mailu. `app/templates/orders/detail.html:777–780` jej vypíše i kontaktu. Na `shots/app-order-detail-375.png` je „Změnit stav s poznámkou“ zavřené a `shots/client-order-detail-375.png` má v historii jen Koncept. Viditelnost poznámky dokládá kód.
- Dopad: Pracovník může považovat vysvětlení opravy za interní. Jakmile začne psát, zmizí i stávající vodítko.
- Návrh: Pod pole trvale uvést „Poznámku uvidí zákazník v historii i bez e-mailu.“ Propojit přes `aria-describedby`. Viditelnost, směrování zpráv i interní komentáře zachovat.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### UX-6 — Po chybě registrace se opět zvýrazní první pole bez ohledu na místo chyby.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `app/templates/platform/signup.html:52–59,72–83,101–108,116–124` dává název firmy vždy do `autofocus`. Chybové odstavce nemají ID, `aria-describedby` u subdomény a hesla odkazuje jen na nápovědu. `shots/platform-signup-375.png` má výšku 1 040 px. Zachycuje zvýrazněný název firmy před odesláním. Fokus po chybě v prohlížeči je `unverified`.
- Dopad: Při chybě hesla se návštěvník na telefonu může ocitnout zpět nahoře bez informace, které pole opravit.
- Návrh: Při chybách nastavit fokus prvnímu chybnému poli v pořadí, přidat `aria-invalid` a ID chyby k nápovědě. Bez chyby zachovat současný začátek formuláře a `autocomplete`.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### ANA-3 — Po uložení položky zůstávají v záhlaví stará částka i původní podklady pro potvrzení.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `app/services/order_service.py:803–807` přepočte součet. `app/routers/orders.py:1369–1384` vrátí pouze `_item_row.html`. Mimo řádek zůstávají částka a varování v `app/templates/orders/detail.html:218–259` i `expected_total` v řádcích 13–20 a 446. Kontrola částky v `app/services/order_service.py:1081–1086` dál funguje.
- Dopad: Po přecenění z 864 na 900 Kč může pracovník vidět „Uloženo“ vedle nového řádku, ale nahoře stále 864 Kč. Při potvrzení pak dostane konflikt s vlastní úpravou.
- Návrh: Po úspěšném uložení aktualizovat ze stejného serverového výpočtu souhrn, varování a odpovídající pole všech formulářů společně. Zachovat rozepsaný termín i poznámku. Nikdy neměnit skrytou částku bez té viditelné ani neoslabit kontrolu při potvrzení.
- Riziko změny pro stávající uživatele: medium
- Effort: M (≤ 1 den)

### ANA-4 — Přechod na další akci může předběhnout automatické uložení ceny.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `app/templates/orders/_item_row.html:26–33,98–102` čeká po `change` 500 ms a mění celé `tr`. Tlačítko dalšího stavu v `app/templates/orders/detail.html:354–378` odesílá samostatný formulář. `app/static/js/app.js:99–112,147–177` na změny položek nečeká.
- Dopad: Po opravě poslední ceny a okamžitém klepnutí na odeslání nabídky může formulář odejít dříve než změna. Riziko závisí na načasování, průběh v prohlížeči je `unverified`.
- Návrh: V rámci detailu označit rozpracovaný řádek už při `input`, skrýt staré „Uloženo“ a před navazující akcí dokončit jeho jediný zápis. Po úspěchu provést původní akci právě jednou, při chybě zůstat u pole. Zachovat původní `data-confirm` i CSRF. Ověřit i rychlý přesun do dalšího pole téhož řádku.
- Riziko změny pro stávající uživatele: medium
- Effort: L (> 1 den)

### ANA-5 — Po částečném úspěchu hromadné změny nelze poznat, které zakázky zůstaly beze změny.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `app/services/order_service.py:1217–1233` vrací chyby po ID. `app/routers/orders.py:1602–1614` předá jen počty v `notice` a vrátí základní seznam. `app/static/js/app.js:187–195` oznámení po čtyřech sekundách skryje.
- Dopad: Vedoucí musí znovu dohledat až dvacet zakázek. I úplné selhání se při tomto průchodu zobrazí jako běžné oznámení.
- Návrh: Při chybě zachovat počet úspěchů a přes stávající `error` ukázat trvalou stručnou informaci s čísly neúspěšných zakázek z autorizované dávky. Použít `urlencode`, omezit délku a nevkládat výjimky ani názvy. Úspěšnou větev ponechat.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### ANA-6 — „Objednat znovu“ nabízí akci i u archivované firmy.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `app/routers/orders.py:875` povolí akci všem pracovníkům. `app/templates/orders/detail.html:138–149` ji zobrazí. `app/services/order_service.py:1512–1519,519–522` vytvoření pro archivovanou firmu odmítne a `app/routers/orders.py:1990–2003` tuto doménovou chybu nezpracuje.
- Dopad: Při dohledání starší zakázky uživatel potvrdí vytvoření konceptu, který nelze založit. Chybí informace o důvodu.
- Návrh: U archivovaného zákazníka ponechat akci na místě jako nedostupnou s vysvětlením. Při souběžné archivaci vrátit lokalizovaný `error` na původní detail, bez automatického obnovení zákazníka.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### ANA-7 — Limit velikosti přílohy v běžném portálu chybí u výběru souboru.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `app/templates/orders/detail.html:654–674` neuvádí limit. `app/routers/attachments.py:117–139` kontroluje velikost a prázdný soubor, u běžné cesty vrací 400/413. `app/main.py:541–547` pro ně vrací JSON. Demo má vlastní pravidla v `app/demo/guard.py:197–207`.
- Dopad: Zákazník na mobilních datech může přenést velký výkres, aby nakonec četl technickou hlášku v bajtech mimo detail.
- Návrh: U výběru uvést účinný limit v MB z konfigurace a zvlášť omezení dema. V `app.js` před přenosem upozornit na prázdný nebo velký soubor. Pro HTML odpověď vrátit srozumitelnou chybu u přílohy. Serverové kontroly ponechat.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### BIZ-2 — PDF uvádí nulový mezisoučet i tam, kde zatím chybí všechny ceny.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `app/services/pdf_service.py:451–459,500–506` začíná nulou a při `quoted_total is None` ji vytiskne i bez jediné oceněné položky. `app/services/order_service.py:854–869` právě v této situaci uchovává `None`. Detail v `app/templates/orders/detail.html:245–259` používá pomlčku.
- Dopad: Odběratel může číst „0,00 Kč“ jako cenu zdarma. U částečně oceněných položek se do PDF nepřenese upozornění z detailu.
- Návrh: V PDF odlišit chybějící částku od skutečné nuly testem `is not None`. Bez cen tisknout pomlčku, při neúplném ocenění doplnit poznámku pod mezisoučtem. Ověřit prázdnou zakázku, nulovou cenu, směs i plnou nabídku. Potvrzenou částku a poznámku o DPH zachovat.
- Riziko změny pro stávající uživatele: low
- Effort: M (≤ 1 den)

### BIZ-3 — „Poslední cena“ může pocházet z dosud neodeslaného konceptu.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `app/services/order_service.py:1387–1404` vylučuje jen zrušené zakázky a vybírá podle vytvoření položky. `app/templates/orders/detail.html:538–546` a `app/static/js/app.js:361–375` tuto hodnotu předvyplní před ceníkovou cenou.
- Dopad: Při další nabídce může pracovník považovat pracovní odhad z konceptu za částku už nabídnutou odběrateli. Datum je datem vložení položky.
- Návrh: Přidat do stejného dotazu stav zdrojové zakázky. U předvyplněné hodnoty zobrazit například „Poslední cena · Koncept · položka z 11. 12.“ Zachovat výběr, předvyplnění, možnost přepsání i omezení na tým.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### BIZ-4 — Společný cenový banner neříká, pro který plán platí 490 Kč.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `shots/www-pricing-375.png` a `app/templates/www/_plans.html:23–28` slibují prvním deseti dílnám cenu 490 Kč a uvádějí standardní cenu 1 490 Kč po skončení bezplatného období. Karty na řádcích 58–80 a podmínky na 141–150 rozlišují Starter a Pro i začátek placení.
- Dopad: Zájemce o Pro může přičíst obě nižší částky svému plánu. Na telefonu jsou podmínky o několik obrazovek dál.
- Návrh: Ve sdíleném banneru výslovně napsat „Starter poté za 1 490 Kč měsíčně“ a „Prvních 10 platících dílen získá Starter za 490 Kč nebo Pro za 1 490 Kč měsíčně“. Zachovat odkaz na podmínky i logiku nabídky.
- Riziko změny pro stávající uživatele: none
- Effort: S (< 2 h)

### SEC-1 — Prohlížeč smí uchovat náhled výkresu až hodinu.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `app/routers/attachments.py:260–288` ověřuje přístup k zakázce, ale vrací JPEG s `Cache-Control: private, max-age=3600`. `app/security/headers.py:80–98` doplní `no-store` jen při chybějící hlavičce.
- Dopad: Na sdíleném počítači smí prohlížeč náhled technické dokumentace hodinu uchovat. Ověřená je politika mezipaměti. Zobrazení po odhlášení ani porušení RLS tím nejsou doloženy.
- Návrh: Odstranit vlastní hlavičku u náhledu a převzít `private, no-store` ze sdíleného middleware. Ověřit výslednou hlavičku JPEG a ponechat kontrolu přístupu i načítání ze stejného původu.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### UX-7 — Nápověda u notifikací popisuje výběr zakázek jako absolutní omezení.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `app/templates/_notification_prefs.html:57–74` uvádí „jen“ a mezi zapojením kontaktu vyjmenovává založení, komentář a soubor. `app/services/notification_service.py:210–215,389–403` zahrnuje i změnu stavu a při prázdném výběru podle zapojení vrací příjemce se souhlasem. `shots/app-profile-375.png` ukazuje týmovou volbu „Jen zakázky přiřazené mně“ a vysvětluje nepřiřazené zakázky. Variantu kontaktu dokládá šablona.
- Dopad: Zákazník po potvrzení nabídky může dostávat zprávy, které podle nápovědy nečekal. Tým může totéž pozorovat při zastupování.
- Návrh: Vysvětlit, že nastavení zakázek je preference, a doplnit změnu stavu. Například „Když výběru nikdo neodpovídá, zprávu mohou dostat i další lidé se zapnutou událostí.“ Zachovat všechny volby, výchozí hodnoty i pravidla §19.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### ARCH-2 — Při stránkování auditního logu se může změnit hledaný výraz.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `app/routers/tenant_admin.py:1083–1092,1108–1114` předává hledaný text přímo. `app/templates/admin/audit.html:201–207` jej řetězí do URL. Například `q=A&B` se po dekódování HTML v odkazu rozdělí na dva parametry. Zakázky už používají `urlencode` v `app/routers/orders.py:142–145`.
- Dopad: Při kontrole firmy se znakem & nebo adresy s + může správce od druhé stránky číst jinou množinu událostí.
- Návrh: Vytvořit `page_qs` z povolených filtrů pomocí stejného principu jako u zakázek. Ověřit cestu Další a Předchozí s `A&B`, `+` a diakritikou.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### UX-8 — V tmavém režimu jsou některé pracovní odkazy příliš tmavé.
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: `shots/app-order-detail-375-dark.png` ukazuje „Upravit“ u slíbeného termínu. `app/templates/orders/detail.html:267–272,616–619` používá `dark:text-brand-500` i u názvu výkresu. Podle `tailwind.config.js:29–30` má `#3b6efb` proti `slate-900` kontrast 4,09∶1, světlejší `#6b94f7` má 6,12∶1. Přílohy na tomto snímku jsou prázdné, barvu odkazu na soubor dokládá šablona.
- Dopad: Drobný odkaz na změnu termínu nebo soubor se hůře čte v dílně. U souboru se při najetí navíc snižuje krytí.
- Návrh: Pro odkazy na tmavé kartě použít `dark:text-brand-400` a při najetí světlejší odstín s podtržením. Přidat viditelný fokus. Změnu omezit na textové odkazy.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

## P3

### ARCH-3 — CSV dohledává každého různého zákazníka dalším dotazem.
- Severity: P3
- Status vs 2026-10-03: new
- Evidence: `app/routers/orders.py:439–452,481–502` načte počty položek dávkově, ale při prvním výskytu každého zákazníka samostatně vyhledá jméno. U 80 různých firem to znamená 80 dotazů navíc.
- Dopad: U rozsáhlejšího exportu roste počet cest do databáze s počtem firem. Prodleva v provozu je `unverified`.
- Návrh: V rámci stávající dávky načíst chybějící dvojice ID a jméno přes `IN` ve stejné RLS relaci. Zachovat i archivovaná jména, pořadí a proudové zpracování.
- Riziko změny pro stávající uživatele: none
- Effort: S (< 2 h)

### UX-9 — Na telefonu chybí přepínač vzhledu a navigace neoznačuje otevřenou sekci.
- Severity: P3
- Status vs 2026-10-03: persisted (UX-22)
- Evidence: `app/templates/base.html:59–105,108–127` má tlačítko vzhledu pouze v široké variantě. `app/static/js/app.js:241–256` pracuje s jediným ID. `app/templates/app_base.html:104–111` nemá indikaci aktivní sekce. Na `shots/app-orders-1280.png` se Zakázky vizuálně neliší od sousedních odkazů. Na `shots/app-orders-375.png` je menu zavřené, obsah panelu dokládá šablona.
- Dopad: Uživatel se systémovým tmavým vzhledem nemůže na telefonu přímo v portálu přepnout režim. Po návratu do menu chybí orientační bod.
- Návrh: Vykreslit stejný ovladač i nad jazyky v panelu. Obě instance svázat přes `data-theme-toggle` a aktualizovat současně. Označit aktivní větev podle cesty, `aria-current="page"` ponechat přesné shodě.
- Riziko změny pro stávající uživatele: low
- Effort: S (< 2 h)

### UX-10 — Web používá pro stejné stavy jiná slova i barvy než portál.
- Severity: P3
- Status vs 2026-10-03: new
- Evidence: `shots/www-features-375.png` uvádí „Rozpracováno“, „Oceněno“ a „Hotovo“. `shots/client-order-detail-768.png` používá „Koncept“, „Naceněno“ a „Připraveno“. `app/templates/www/features.html:47–54` barví nabídku žlutě, `app/templates/orders/_status_badge.html:3–21` touto barvou označuje výrobu. Štítek Naceněno používá v portálu indigo.
- Dopad: Při přechodu z ukázky do portálu se uživatel musí zorientovat ve druhé sadě označení.
- Návrh: V `app/templates/www/features.html` a `app/templates/www/_hero_mock.html` použít existující přeložené názvy a barvy aplikace. Verzálky ponechat na CSS. Zachovat pojmy v portálu, pořadí i slovesa tlačítek.
- Riziko změny pro stávající uživatele: none
- Effort: S (< 2 h)

### UX-11 — České přihlášení a vlastní položka obsahují anglické výrazy.
- Severity: P3
- Status vs 2026-10-03: persisted (UX-21)
- Evidence: `shots/app-login-375.png` obsahuje „Přihlášení do workspace“, `shots/app-order-detail-375.png` „vlastní položka (free-text)“. Oba překlady jsou v `app/locale/cs/LC_MESSAGES/messages.po:3676–3677,4397–4398`. Text „free-text“ zůstává i na `shots/client-order-detail-375-dark.png`.
- Dopad: Nově pozvaný nákupčí může vnímat workspace jako další účet a nepoznat význam volby při ručním zadání.
- Návrh: V českém katalogu použít „Přihlášení do portálu“ a „vlastní položka (volný text)“. Zachovat `msgid`, ostatní jazyky i názvy sekcí.
- Riziko změny pro stávající uživatele: none
- Effort: S (< 2 h)

## Stažené nálezy mimo součet

### ARCH-1 — Místní CSS nedokázalo zobrazit aktuální responzivní šablony. ~~withdrawn~~ (artefakt starého CSS)
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: Po sestavení má `app/static/css/app.css:1` (SHA-256 začíná `eb49c325f885`) pravidla `md:table-cell`, `max-sm:flex`, `sm:hidden` i `lg:grid-cols-5`. Na `shots/app-orders-1280.png` a `shots/client-orders-768.png` jsou všechny sloupce.
- Dopad: Původní zmizení sloupců se neopakuje. Místní posuv na tabletu řeší RWD-15.
- Návrh: Před dalším snímkováním opět sestavit styly přes `scripts/build_tailwind.sh` a zaznamenat otisk. Šablony kvůli tomuto nálezu neměnit.
- Riziko změny pro stávající uživatele: none
- Effort: S (< 2 h)

### RWD-10 — Mobilní řádek položky ořezával cenu a součet. ~~withdrawn~~ (artefakt starého CSS)
- Severity: P2
- Status vs 2026-10-03: new
- Evidence: Na `shots/app-order-detail-375.png` i `shots/client-order-detail-375-dark.png` jsou celé ceny 32,00 a 12,00 i součty 576 Kč a 288 Kč. Jednotky m a ks jsou pod množstvím. Skládání v `app/templates/orders/_item_row.html:51–81` funguje.
- Dopad: U obou položek lze ověřit částky bez posunu. Delší desetinné hodnoty jsou `unverified`.
- Návrh: Zachovat tři hodnoty vedle sebe. Rozměry polí řeší RWD-11, popisky UX-12.
- Riziko změny pro stávající uživatele: none
- Effort: S (< 2 h)

## Koncept pro zařízení

V `app/static/css/input.css` zavést v `@layer components` společné `.page-actions`, `.record-table`, `.field`, `.touch-target` a `.scroll-region`. Pro popisky a akce přidat makra `_controls.html` vedle `_breadcrumbs.html` a `_flash.html`. Zachovat pořadí HTML, oprávnění a názvy.

| Šířka | Rozvržení |
|---|---|
| 360–639 px | Okraje 16 px, jeden sloupec, viditelné filtry. Akce se zalomí u titulku. Na webu jedno kritérium srovnání na blok. |
| 640–767 px | Okraje 24 px, krátká pole po dvou, karty pod sebou. Na šířku omezit menu i spodní lištu podle `dvh`. |
| 768–1023 px | Přehled a ceník po dvou, souhrn zakázky ve třech sloupcích. Tabulky pro katalog, materiál a zakázky kontaktu. Karty pro zakázky týmu a audit. |
| 1024–1279 px | Kompaktní tabulky. Při nedostatku místa zachovat kartu podle šířky kontejneru. |
| 1280–1535 px | Pro notebooky včetně 1440 px zachovat `max-w-6xl`, ubrat odsazení buněk a nezalamovat čísla zakázek. |
| 1536 px a více | Na monitoru 1920 px rozšířit jen široké tabulky podle potřeby až na 1440 px. Detaily, formuláře a texty webu ponechat užší. |

**Horní navigace.** `base.html` ponechá logo vlevo a menu vpravo. `app_base.html` a `www/www_base.html` dál dodají stejné položky. Řádek od 768 px pro kontakt, 1024 pro web a 1280 pro tým, pokud se vejde. Jinak `#mobile-nav` s vlastním posuvem, jazykem a vzhledem. `app.js` zajistí Escape, návrat fokusu a `aria-expanded`.

**Seznamy a detail.** V `orders/list.html` přepínat `md` pro kontakt a `lg` pro tým pomocí úplných názvů tříd v Jinja. Na kartě zachovat řazení podle termínu, částku a pracovníka podle role. Jinde skládat buňky jednoho řádku přes CSS s přeloženými popisky. Zachovat záhlaví pro čtečky a jediný výběr řádku. SLA zůstane posuvná matice. V `orders/detail.html` na telefonu spojit částku a oba termíny do kompaktního bloku. Pod ním viditelný aktuální krok a dnešní tlačítka. V `orders/_item_row.html` ponechat tři hodnoty vedle sebe s čitelnými popisky a jedinou sadou polí pro HTMX. Pouze stávající lišta hromadných změn bude pevná a rezervuje si místo.

**Měřítko a kontrola.** Písmo 12/14/16/20/24 px pro metadata, tabulky, vstupy, mezititulky a titulky. Mezery 4/8/12/16/24/32 px, dotyk nejméně 44 × 44 px. Použít `inputmode` a `autocomplete` podle účelu. Po sestavení CSS zkontrolovat přihlášenou roli na každém snímku, ověřit tým i kontakt, CS/EN/DE, oba vzhledy, otočení a klávesnici. Od 360 do 1920 px musí být poslední akce dostupná bez vodorovného posunu stránky.
