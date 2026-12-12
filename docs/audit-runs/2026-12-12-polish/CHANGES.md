# Souhrn změn ke schválení — „Polish" 2026-12-12

**Stav:** připraveno na větvi `improve/polish-2026-12` (PR do `main`).
**Nic není nasazeno.** Nasazení až po vašem schválení: merge PR → `main` → fast-forward
`production` (CLAUDE.md §11, §20).

## Jak vznikalo

1. **Zadání** ([BRIEF.md](BRIEF.md)): multi-role review (analýza, architektura,
   bezpečnost, byznys logika, UX, zařízení). Žádné změny workflow ani pojmů.
2. **Dvě nezávislá review:** Fable ([fable.md](fable.md), 39 nálezů) a Codex
   GPT-6.3 Astra ([codex.md](codex.md), 40 nálezů). Oba nad stejnými screenshoty
   ze 4 šířek.
3. **Hodnocení a plán** (Opus, [PLAN.md](PLAN.md)). Oba výstupy se doplňují: Fable
   je silnější v designovém systému, Codex v byznys logice.
4. **Kontrola plánu Fablem** ([PLAN_REVIEW.md](PLAN_REVIEW.md)): verdikt *go with
   changes*, 14 povinných úprav, všechny zapracované.
5. **Implementace:**
   - Tým A (Opus): logika, backend, bezpečnost, texty.
   - Tým B (Codex GPT-6.3 Astra): design a zařízení, v odděleném worktree.
6. **Revize:**
   - code review týmu A Fablem ([REVIEW_TEAM_A.md](REVIEW_TEAM_A.md)), 1× P1 a 4× P2,
     vše opraveno;
   - panel hodnotitelů pro design: 3 persony, nezávislý designér a code review od
     Fable ve dvou kolech plus ověřovacím kole ([PANEL_ROUND1.md](PANEL_ROUND1.md),
     [PANEL_ROUND2.md](PANEL_ROUND2.md));
   - srovnání před/po: [compare/](compare/).

## Co se změní pro uživatele

### Ochrana práce a dat (tým A)

| Změna | Proč |
|---|---|
| Úprava zakázky archivovaného zákazníka už **tiše nepřepíše zákazníka** na jinou firmu | Formulář dřív předvybral první aktivní firmu. Uložení samotného data pak zakázku přesunulo k cizí firmě. |
| Neuložená změna položky (zakázku mezitím někdo posunul, výpadek Wi-Fi, vypršelé přihlášení) se **ukáže u řádku** | Dřív to vypadalo jako uložené, i když nebylo. |
| Po změně ceny se **částka v hlavičce hned aktualizuje** | Potvrzení hned po úpravě už nekončí chybou „nabídka se změnila“. Cizí změna (kolega v jiném okně) se ale dál nepřevezme. Ochrana LOGIC-2 platí. |
| Příliš dlouhý název nebo popis položky skončí srozumitelnou hláškou | Dřív to byla chybová stránka a rozepsaný text se ztratil. |
| Chyby formulářů (400/409/413/422) se v prohlížeči ukážou jako hláška na zakázce, ne jako holý JSON | API a HTMX dostávají dál JSON. |
| Vypršelé přihlášení při odeslání formuláře vrátí uživatele po přihlášení na stejnou stránku s vysvětlením | Dřív končil na stránce „Method Not Allowed“. |
| Export CSV a POHODA z pracovní fronty („Po termínu“ apod.) obsahuje jen zakázky dané fronty | Dřív exportoval všechny zakázky. |

### Byznys a texty (tým A)

| Změna | Pozn. |
|---|---|
| Poznámka k cenám (DPH) dodavatele je vidět i u částky a ve větě „Potvrzujete …“, ne jen v PDF | Jen když ji dodavatel vyplnil. |
| PDF bez cen ukazuje u mezisoučtu „—“ místo „0,00 Kč“ a při neúplném nacenění přidá poznámku | |
| Seznam zakázek ukáže tlumeně termín, který zákazník požadoval, pokud zatím žádný není slíbený | |
| U „poslední ceny“ ve výběru z katalogu je vidět číslo a stav zdrojové zakázky | Odhad z konceptu se tak nesplete s nabídnutou cenou. |
| Hromadná změna stavu: když něco neprojde, zůstane na obrazovce červená hláška s čísly nezměněných zakázek | Dřív modrá hláška, která za 4 s zmizela. |
| „Objednat znovu“ je u archivovaného zákazníka neaktivní a ukáže důvod | |
| Archivovaný zákazník má v seznamu zakázek dál vidět své jméno | |
| Texty: „Přihlášení do portálu“ (místo „workspace“), „vlastní položka (volný text)“, upozornění, že poznámku ke změně stavu vidí zákazník, přesnější nápověda k notifikacím (§19), ceníkový banner říká, pro který plán cena platí, maketa na webu používá pojmy a čísla z aplikace | cs + de |
| Registrace: po chybě se kurzor přesune na první chybné pole | |

### Přílohy a bezpečnost (tým A)

| Změna | Riziko pro stávající uživatele |
|---|---|
| **Nově povolené:** STEP/STP/STL/IGES (web je sliboval), XLSX/DOCX | Žádné. Co procházelo, prochází dál. |
| **Nově blokované i jako `octet-stream`:** spustitelné soubory, skripty, HTML/SVG, Office s makry (`.exe`, `.bat`, `.js`, `.html`, `.svg`, `.xlsm` …) | Nízké. Zákazník by poslal takový soubor jen omylem. |
| **ZIP výslovně povolen** (rozhodnutí provozovatele 12. 12. 2026), ať prohlížeč pošle jakýkoli MIME typ; `něco.zip.exe` zůstává blokované | Žádné. Dřív ZIP procházel jen náhodou (podle prohlížeče). |
| Formulář ukazuje limit velikosti a povolené typy; příliš velký soubor se odmítne ještě před odesláním; tlačítko „Nahrát“ zůstává aktivní po celou dobu přenosu | |
| Náhledy výkresů: `private, no-cache` + ETag | Po odhlášení nejsou v cache použitelné bez kontroly přístupu, ale znovu se nestahují zbytečně. |
| Flash zprávy zmizí z adresy po zobrazení (reload je nezopakuje) a mají délkový strop | |

### Údržba (tým A)

- `app.css` v repu je opět aktuální; nový workflow `css-fresh.yml` hlídá, aby
  nezastaral. Workflow je **oddělený od `ci.yml`**, takže nikdy nezablokuje nasazení.
  Pravidlo je v CLAUDE.md §22.
- CSV export načítá jména zákazníků po dávkách (bez N+1), audit log správně kóduje
  filtry ve stránkování.

### Design a zařízení (tým B — Codex GPT-6.3 Astra)

Cíl: telefon a tablet na úroveň desktopu, bez změny pracovních postupů a pojmů.
Všechno, co je dnes na obrazovce, zůstalo (hlídá to automatický inventář odkazů,
formulářů, polí a navigace na 32 stránkách pro obě role).

| Oblast | Co se změní |
|---|---|
| **Vodorovné posouvání** | Dřív se stránka posouvala do strany ve **30** případech (hlavně iPad na výšku). Teď **0** na všech šířkách 375–1920 |
| **Hlavička a menu** | Na desktopu stejné položky ve stejném pořadí. Aktuální sekce je zvýrazněná (dřív nebyla). Na telefonu a iPadu na výšku jedno menu, v něm nahoře jazyk a tmavý režim, jméno přihlášeného, pak navigace, profil a odhlášení. Lupa pro stávající vyhledávání (Ctrl K / ⌘K) |
| **Seznam zakázek** | Na telefonu a tabletu karty: číslo, stav, název, zákazník, částka, termín, kdo odpovídá, kdy vytvořeno. Na telefonu je „Nová zakázka“ u nadpisu a filtr se dá sbalit. Otevře se sám, když je nějaký aktivní. Stavové štítky se nelámou. Šipka u „Termín“ ukazuje řazení |
| **Katalog, materiál, tým, audit** | Na telefonu karty s cenou, stavem skladu a akcemi (dřív byly useknuté). Od 640 px tabulka jako dřív |
| **Detail zakázky** | Na telefonu se stavový pruh posune na aktuální krok a ukazuje „Krok 5 z 8“. Pole položky mají popisky a číselná pole numerickou klávesnici. Dotykové prvky mají aspoň 44 px |
| **Přehled** | Tlačítko „Nová zakázka“, kompaktní statistiky, v aktivitě celé číslo zakázky a změna stavu. Na telefonu je 8 událostí a zbytek pod „Zobrazit starší“ |
| **SLA** | Otevře se na posledních týdnech, s lepším kontrastem buněk |
| **Web** | Srovnávací tabulka ERP na telefonu jako bloky (dřív uříznutá), ceny se nelámou, sekce na velkém monitoru využijí šířku |
| **Tisk, tmavý režim, přístupnost** | Tisk bez hlavičky a menu. Formuláře v tmavém režimu mají správné barvy prohlížeče. Zlepšené popisky pro čtečky obrazovky (i směr řazení) |

**Co se záměrně nedělalo** (hodnotitelé to navrhli, ale změnilo by to orientaci):
přesun exportů CSV/POHODA do skrytého menu, dvousloupcový detail zakázky na velkém
monitoru, širší kontejner.

#### Panel hodnotitelů (dvě kola + kontrola)

| Hodnotitel | Kolo 1 | Kolo 2 |
|---|---|---|
| Jaroslav, vedoucí výroby (telefon, iPad) | přijmout s úpravami | přijmout s úpravami, bez veta |
| Petra, nákupčí zákazníka (telefon, notebook) | přijmout s úpravami | přijmout s úpravami, bez veta |
| Lenka, kancelář, jen desktop | — | přijmout s úpravami; „na desktopu se nic nepřesunulo“ |
| Senior designér (nezávislé hodnocení kvality) | — | přijmout s úpravami, 6,5/10 |
| Code review (Fable) | — | sloučit po opravách |

Všechny připomínky z kol 1 a 2 Codex opravil: P1–P9 a R1–R12. Mezi nimi byla jedna
regrese z redesignu (SLA na telefonu), [PANEL_ROUND1.md](PANEL_ROUND1.md),
[PANEL_ROUND2.md](PANEL_ROUND2.md).

**Ověřovací kolo:**

- Designér potvrdil R1–R12 a zvedl hodnocení na **7,5/10** (telefon 5 → 7,5, tablet
  5 → 8, desktop beze změny 7).
- Našel ještě jednu regresi, kterou jsem opravil: výběr stavu v hromadné změně na
  telefonu byl úzký.
- Fable dal verdikt **sloučit**. Jeho jedinou podstatnou připomínku jsem opravil:
  filtr zakázek je na desktopu vidět i bez JavaScriptu.

Celkem 3 persony bez veta, designér „přijmout“ po opravách, Fable „sloučit“.

## Ověření

| Kontrola | Výsledek |
|---|---|
| `pytest` (celá sada) | **1168 passed**, 2 skipped (výchozí stav 1138) |
| `ruff check`, `ruff format --check`, `mypy app/` | čisté |
| `app.css` odpovídá šablonám (stejná kontrola jako `css-fresh.yml`) | ano |
| Prohlížečové E2E na finálním kódu (systémový Chrome, lokální server) | **16/16**: autosave a karta částky, souběžná úprava, výpadek sítě, 409, flash, přílohy (exe odmítnuto, STL přijato), chybová stránka 422, vypršelé přihlášení, bez chyb v konzoli |
| Inventář UI před/po: odkazy, formuláře, pole, navigace na 32 stránkách, obě role | nic nezmizelo |
| Vodorovné posouvání (256 kombinací stránka × šířka × motiv) | 30 → **0** |
| Migrace | **žádné** |

## Známé meze

- Po nacenění poslední položky ukazuje stepper (např. potvrzovací dialog „nejsou
  všechny ceny“) starý stav, dokud se stránka neobnoví. Server je bezpečný: rozhoduje
  podle aktuálních dat.
- Limit velikosti, který vrací přímo proxy vrstva (soubor o víc než 1 MB nad limitem,
  když neběží JavaScript), dál odpovídá technickou hláškou. Kontrola v prohlížeči
  ho ale zachytí ještě před odesláním.
- Design je ověřený v Chrome s emulací dotyku. **Fyzický iPhone/iPad (Safari)
  ověřený není.** Doporučuji po nasazení krátkou kontrolu na skutečném zařízení
  (menu, hledání, hromadná změna stavu, krokovač).
- Kosmetika, která zůstala: na 1024 px jsou položky menu blíž u sebe. Zalomený
  řádek metadat v kartě zakázky může začínat tečkou „·“.
- Staff na iPadu na výšku (768 px) má místo lišty menu tlačítko s menu. Je to
  vědomá změna, protože lišta se tam dřív nevešla a stránka ujížděla. Hodnotitelé
  ji přijali.

## Návrhy ke schválení (záměrně neimplementováno — mění chování)

Rozhodnuto provozovatelem 12. 12. 2026 a implementováno:

- **Nahrávání příloh i u zakázek „Ve výrobě“ a dál:** personál vidí formulář
  v každém stavu kromě „Zrušeno“ (fotka z dílny). Zákazník beze změny: jen
  u konceptu a jen s oprávněním „smí nahrávat soubory“.
- **ZIP v přílohách:** povolen (viz výše).

Zbývá:

1. **Odloženo z review:**
   - odstranění `unsafe-inline` z CSP,
   - čekání přechodu stavu na rozpracovaný autosave,
   - vícenásobný upload,
   - hledání a stránkování katalogu,
   - bezrodé tvary v „Poslední aktivitě“ (okomentoval/a),
   - DPH poznámka v e-mailu s nabídkou,
   - širší kontejner na monitoru,
   - PWA ikony.

## Nasazení (až po schválení)

1. Merge PR do `main` → CI zelené.
2. `production`: `git merge --ff-only origin/main` → push → `deploy-production.yml`.
   Bez migrací; rollback = předchozí image.
3. Po nasazení: přihlášení do fiktivního tenanta a kontrola seznamu zakázek na
   telefonu/tabletu, detailu, nahrání STL a PDF.
