# Hodnocení review + plán implementace (Opus, 2026-12-12)

Vstupy: [BRIEF.md](BRIEF.md) · [fable.md](fable.md) (39 nálezů) · [codex.md](codex.md)
(40 aktivních nálezů, GPT-6.3 Astra) · [opus-notes.md](opus-notes.md) (vlastní kontrolní
poznámky před čtením).

## 1. Hodnocení obou review

| | Fable | Codex (GPT-6.3 Astra) |
|---|---|---|
| Pokrytí rolí | všech 6, těžiště RWD/UX | všech 6, těžiště RWD/UX + logika |
| Kvalita evidence | výborná — měřil `scrollWidth` na repro s produkčním CSS, skript přes všechny šablony (95/134 polí 14 px, 14 variant tlačítka) | výborná — `soubor:řádek` u každého tvrzení, kontrastní poměry spočítané, poctivé `unverified` |
| Stale CSS | sám dohledal příčinu, nález přepsal na ARCH-1 + CI pojistku | **první si všiml**, po přegenerování 2 nálezy stáhl, 2 doplnil |
| Silné stránky | systémové návrhy (jedno pravidlo v `input.css` místo 60 šablon), konkrétní breakpointy, hledání bez tlačítka, JSON chyby v prohlížeči, DPH poznámka jen v PDF, upload allow-list | hlubší logické vady: **archivovaný zákazník se tiše přepíše při úpravě termínu**, export ignoruje frontu, chybějící `maxlength`, stará částka po autosave → konflikt při potvrzení, PDF „0,00 Kč" bez cen |
| Slabiny | méně byznys-logiky; některé návrhy větší (sjednocení 60 šablon, CSP) | koncept pro zařízení méně konkrétní v kódu; několik návrhů s vyšším rizikem (ANA-4 race, L) |
| Kalibrace severity | střízlivá (2× P1) | o stupeň přísnější (4× P1, z toho 2 bych dal P2) |

**Shoda (nezávisle, = vysoká jistota):** navigace přetéká na 768 px (oba P1/P2) ·
seznam zakázek přepínat na tabulku až od `lg` · katalog/materiál/tým/audit potřebují
mobilní karty · stepper se neposune na aktuální krok · „Poslední aktivita" usekne číslo
zakázky · neúspěšný autosave (409) se neukáže · mobilní menu bez vlastního posuvu ·
pole/akce nejsou na dotyk · kontakty na detailu zákazníka · „workspace"/„free-text" ·
pojmy v maketě na webu · řádky katalogu/materiálu bez odkazu · chybějící labely.

**Co zachytil jen jeden:** Fable — JSON chyby, hledání bez tlačítka, DPH poznámka,
upload typy, tisk, `color-scheme`, PWA ikony, zakázka z přehledu, prázdné `input.css`.
Codex — archivovaný zákazník, export fronty, `maxlength`, stará částka, PDF nula,
„poslední cena" z konceptu, ceník banner, cache náhledu, nápověda notifikací, audit
paging, částečné selhání hromadné změny, reorder u archivovaného zákazníka.

**Moje kontrolní poznámky** (opus-notes.md): oba zachytili všech 5 platných bodů.

**Verdikt:** obě review jsou použitelné a doplňují se — Fable je silnější v designovém
systému a UX, Codex v byznys logice. Pro implementaci RWD/designu beru jako základ
Fablův koncept (breakpointy `lg`, jedno pravidlo pro dotyk, `input.css` komponenty),
doplněný Codexovými detaily (pásma, SLA scroll, kontrasty).

## 2. Principy implementace

1. **Nic, co by stálý uživatel musel znovu hledat.** Stejné sekce, pořadí, názvy,
   pozice primárních tlačítek. Na tabletu se lišta změní na hamburger se stejnými
   položkami — jediná viditelná změna navigace.
2. **Žádné migrace.** Žádná změna stavového automatu, notifikačního routingu, billingu.
3. **Každá logická změna má test.** Celá sada (1138) musí zůstat zelená + ruff + mypy.
4. **Vizuální změny přes jedno místo** (`input.css`, sdílené partialy) a ověřené
   screenshoty před/po na 375/768/1024/1280/1920, světle i tmavě, staff i kontakt.
5. Vše na větvi `improve/polish-2026-12` → PR. **Bez merge do `main`/`production`.**

## 3. Rozdělení práce

* **Tým A — Opus (logika, backend, bezpečnost, copy):** vlna 1 + 2 níže.
* **Tým B — Codex GPT-6.3 Astra (design & RWD):** vlna 3, v samostatném worktree
  `improve/rwd-codex`, s jasně vymezenými soubory. Výsledek posoudí **panel hodnotitelů**
  (4 role, viz § 5) — co neprojde, se nevezme.
* **Fable:** revize tohoto plánu (před implementací) a finální code review.

Vlastnictví souborů (kvůli souběhu): Tým B smí měnit `input.css`, `tailwind.config.js`,
`base.html`, `app_base.html`, `www/*`, list šablony (`orders/list.html`,
`products/list.html`, `assets/list.html`, `admin/users.html`, `admin/audit.html`,
`admin/sla.html`), `dashboard/index.html`, `customers/detail.html`, `_status_badge.html`,
`_palette.html`, `palette.js`, `admin/profile.html`, `me/profile.html`, vizuální třídy v
`orders/detail.html` + `orders/_item_row.html`, a v `app.js` jen navigaci / stepper /
bulk-bar. Tým A vše ostatní; v `orders/detail.html` a `app.js` jen ohraničené bloky.
Konflikty řeší Opus při slučování.

## 4. Vlny

### Vlna 1 — chrání práci a data (Tým A)

| ID | Co | Zdroj | Riziko |
|---|---|---|---|
| W1-1 | Úprava zakázky archivovaného zákazníka: v `<select>` vždy nabídnout aktuálního zákazníka (označení „archivováno"), server odmítne změnu na archivovaného jiného | Codex BIZ-1 | low |
| W1-2 | Autosave položky: chyba 409/422/5xx/síť se ukáže u řádku (swap 409/422 + `htmx:responseError`/`sendError` hláška) | oba (Fable ANA-1, Codex UX-1) | none |
| W1-3 | Po uložení položky aktualizovat souhrn částky a `expected_total` (OOB swap), ať staff potvrzení nekončí falešným „nabídka se změnila" | Codex ANA-3 | medium → pečlivé testy |
| W1-4 | `maxlength` + validace v service (název 255, popis položky 2000, poznámky) s hláškou u pole | Codex ANA-2 | low |
| W1-5 | 400/409/413/422 v prohlížeči: redirect zpět s `?error=` (stejný origin, `/app/…`) nebo HTML chybová stránka; API/HTMX beze změny | Fable ANA-2 | low |
| W1-6 | Export CSV/POHODA respektuje `queue` z přehledu | Codex ANA-1 | low |
| W1-7 | Vypršelé přihlášení při POST → `next` = Referer (stejný origin), flash „odešlete znovu" | Fable ANA-6 | none |

### Vlna 2 — byznys, bezpečnost, copy (Tým A)

| ID | Co | Zdroj |
|---|---|---|
| W2-1 | Cenová poznámka (DPH) i na obrazovce pod částkou a v potvrzovací větě | Fable BIZ-1 |
| W2-2 | PDF: bez cen pomlčka místo „0,00 Kč", poznámka při neúplném ocenění | Codex BIZ-2 |
| W2-3 | Přílohy: rozšířit povolené typy o STEP/STP/STL/IGS/IGES (podle přípony), XLSX/DOCX/ZIP; `octet-stream` dál přijmout, ale **zakázat spustitelné/skriptové přípony** (exe, bat, cmd, com, msi, scr, ps1, vbs, js, jar, html, htm, svg, xlsm, docm …). Limit velikosti u výběru souboru. Co dnes projde, projde dál (kromě nebezpečných přípon). | Fable BIZ-2/SEC-1, Codex ANA-7 |
| W2-4 | Náhled přílohy `Cache-Control: private, no-store` | Codex SEC-1 |
| W2-5 | Flash `notice`/`error` odstranit z URL po zobrazení (`history.replaceState`), délka ≤ 300 | Fable SEC-2 |
| W2-6 | Audit log: stránkování přes `urlencode` | Codex ARCH-2 |
| W2-7 | CSV export: jména zákazníků dávkově (N+1) | Codex ARCH-3 |
| W2-8 | Hromadná změna: při částečném selhání trvalá chyba s čísly zakázek | Codex ANA-5 |
| W2-9 | „Objednat znovu" u archivovaného zákazníka: nedostupné s vysvětlením + ošetřená chyba | Codex ANA-6 |
| W2-10 | „Poslední cena" ukáže stav zdrojové zakázky (Koncept / Naceněno…) | Codex BIZ-3 |
| W2-11 | Copy: „Přihlášení do portálu", „vlastní položka (volný text)", bezrodý feed, nápověda notifikací (§19 beze změny chování), poznámka ke změně stavu „uvidí zákazník", ceník banner (pro který plán platí 490 Kč), pojmy a čísla v maketě webu = aplikace | oba |
| W2-12 | Seznam zakázek: když chybí slíbený termín, tlumeně požadovaný „(požad.)" | Fable BIZ-4 |
| W2-13 | Signup: fokus na první chybné pole + `aria-invalid` | Codex UX-6 |
| W2-14 | Labely: filtry zakázek, příloha, audit od/do, pozvánky (sr-only kde je to kompaktní) | oba |
| W2-15 | `app.css` commitnout čerstvý + CI krok „build Tailwind → diff" + řádek v CLAUDE.md | oba (ARCH-1) |

### Vlna 3 — design & zařízení (Tým B: Codex GPT-6.3 Astra)

Zadání pro Codex = Fablův „Koncept pro zařízení" + Codexova pásma, konkrétně:

| ID | Co |
|---|---|
| W3-1 | **Navigace:** řádková od `lg` (staff musí změřeně vejít na 1024 a 1280 i s „Přepnout"), do 1023 px zásuvka s vlastním posuvem `100dvh`, Správa + účet rozepsané pod sebou, téma + jazyky v zásuvce, `aria-controls` opravit, aktivní sekce zvýrazněná, dropdowny zavírat Esc/klikem vedle |
| W3-2 | **Hledání:** viditelné tlačítko s lupou (otevře existující paletu), na `lg+` hint `Ctrl K` |
| W3-3 | **`input.css` design základ:** `@media (pointer:coarse)` pole 16 px / 44 px, `color-scheme` podle `.dark`, `@media print`, `.link-action` dotykové cíle, komponenty `.btn*`, `.input`, `.card`, `.badge` = **dnešní většinová varianta** (vzhled se nemá posunout) |
| W3-4 | **Seznamy:** zakázky staff tabulka od `lg` (kontakt od `md`), nowrap čísla/částky/data, „Vytvořeno" od `xl`, karta s odpovědnou osobou + řazení podle termínu; katalog, materiál, tým, audit → karty pod `lg` dle vzoru zakázek; kód/SKU jako `<a>`; checkbox 44 px dotyková plocha; bulk-bar safe-area + odsazení |
| W3-5 | **Přehled:** kompaktní statistiky na telefonu, aktivita nezkracuje číslo zakázky (zalomení) a na telefonu jen prvních 8 + „Zobrazit starší", tlačítko „Nová zakázka" v hlavičce, nowrap čísla |
| W3-6 | **Detail zakázky (jen vzhled):** stepper se posune na aktuální krok + „Krok N z 8" na telefonu + fade, akce v hlavičce v jedné řadě, pole položek `inputmode="decimal"`, popisky `text-xs slate-600`, přidání položky s viditelnými popisky na telefonu, tmavé odkazy `brand-400` |
| W3-7 | **Detail zákazníka:** řádek kontaktu na telefonu, flash pod hlavičkou |
| W3-8 | **SLA:** výchozí posun na poslední týdny, čitelné číslice v buňkách |
| W3-9 | **Web:** sekce na plnou šířku (konec „krabice" na 1920), mobilní srovnání s ERP po blocích, navigace bez lámání |
| W3-10 | **Široký monitor:** seznamy `2xl:max-w-[96rem]`, ostatní beze změny |
| W3-11 | Ikony na plochu (`apple-touch-icon`, manifest) + `theme-color` |
| W3-12 | **Pojistka:** layout smoke skript (Playwright, systémový Chrome, sandbox ON) — `scrollWidth ≤ innerWidth` pro klíčové stránky × 375/768/1024/1280, mimo výchozí pytest |

**Vědomě odloženo (vyšší riziko / mimo polish):** odstranění `unsafe-inline` z CSP
(Fable SEC-3), čekání přechodu stavu na autosave (Codex ANA-4, L), vícenásobný upload
(Fable ANA-4 — mění počet notifikací), hledání/stránkování katalogu (ARCH-3), sjednocení
popisků stavů na jedno místo (ARCH-2), převod *všech* 60 šablon na komponenty
(jen ty, kterých se vlna 3 dotkne), dvousloupcový detail na monitoru.

## 5. Panel hodnotitelů pro design (po vlně 3)

Čtyři nezávislí hodnotitelé dostanou screenshoty **před** (`shots/`) a **po**
(`shots-after/`) a změněné šablony; každý dá ke každé W3 položce verdikt
`přijmout / upravit / zamítnout` se zdůvodněním:

1. **Stálý uživatel z dílny** (Opus persona: vedoucí výroby 50+, telefon v dílně, tablet
   v kanceláři) — „najdu všechno tam, kde to bylo?"
2. **Zákazník dodavatele** (Opus persona: nákupčí, portál otevírá jednou týdně).
3. **UX / vizuální designér** (Fable) — konzistence, hierarchie, polish.
4. **Přístupnost & kvalita kódu** (Fable) — kontrast, fokus, klávesnice, regresní riziko.

Zamítnutá položka se vrátí; „upravit" opraví Opus. Rozhodnutí se zapíše do
`PANEL.md`.

## 6. Ověření před předáním

- `pytest` celý, `ruff check`, `ruff format --check`, `mypy app/`.
- Layout smoke (W3-12) na všech šířkách.
- Screenshoty po změně (`shots-after/`) + srovnání.
- E2E klikání lokálně (staff + kontakt): vytvoření zakázky, položky, nabídka, potvrzení,
  příloha, komentář, hromadná změna, export — bez chyby konzole a bez 5xx.
- Finální code review: Fable (+ Codex `review` jako druhý pohled).
- `CHANGES.md` — souhrn pro schválení. **Nic se nenasazuje.**
