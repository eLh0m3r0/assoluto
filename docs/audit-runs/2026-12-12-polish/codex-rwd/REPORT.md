# Assoluto · vlna 3 · tým B

Větev `improve/rwd-codex` navazuje na sloučení `564167e`. Poslední změna šablon je `300d830`. Změny týmu A zůstaly zachované.

## Výsledky

- **Inventář prošel.** `inventory_diff.py` vypsal `RESULT: OK`. Na 30 společných stránkách nezmizel žádný odkaz, formulář, pole, navigační položka ani popisek tlačítka. Přibyly odkazy z kódu materiálu, SKU a týmového přehledu. Skript díky nim našel ještě detail materiálu a produktu.
- **Vodorovné přetečení kleslo z 30 případů na 0.** Výchozí sada měla 240 kombinací, nová má 256. Kontrola proti zadané šířce prošla i bez tolerance 1 px. Všech 256 hlaviček měřilo 57 px.
- **Pytest** na `portal_codex_test` prošel v 1 164 případech. Dvě kontroly se přeskočily kvůli nedostupným XSD pro POHODA a Money S3. Všech 15 varování souvisí se zastarávajícím voláním v knihovně slowapi.
- **Layout smoke na portu 8002 končí s kódem 1.** Všech 372 vykreslených kombinací prošlo včetně kontroly jazyka, typu ukazatele, šířky a jednořádkové hlavičky o výšce 57 px. Zbylých 60 pokusů vrací HTTP 404. Na serveru chybí údaje provozovatele pro `/terms`, `/privacy`, `/dpa`, `/cookies` a `/imprint`. Stejnou 404 pro `/terms` zachycují obě sady snímků.
- **Doplňková kontrola právních stránek** použila stejné šablony s ukázkovými údaji provozovatele vykreslené lokálně do HTML. Chrome načetl toto HTML a aktuální statické soubory. Prošlo všech 60 kombinací a 12 kontrol tiskového zobrazení DPA. Obsah dohody zůstal viditelný, hlavička a patička se skryly. Konfigurace serveru se nezměnila.

| Druh položky | Před | Po na stejných 30 stránkách | Po na všech 32 stránkách |
|---|---:|---:|---:|
| Odkazy | 451 | 454 | 488 |
| Formuláře | 84 | 84 | 88 |
| Pole | 212 | 212 | 222 |
| Navigace | 360 | 360 | 392 |
| Tlačítka | 149 | 170 | 180 |

Čísla jsou součty jedinečných normalizovaných hodnot po stránkách. Skript porovnává množiny. Neověří pořadí ani vícenásobný výskyt stejné hodnoty.

## Změny podle zadání

| Položka | Co se změnilo |
|---|---|
| W3-12 · `b5b3be7` | Samostatný `scripts/layout_smoke.py` ověřuje veřejný web, tým a kontakt v cs/en/de. Na 375, 768 a 1024 px emuluje dotyk, na 1280 px myš. |
| W3-3 · `aea636d` | Společné třídy tlačítek, polí, karet a štítků, dotyková pole 16 px a nejméně 44 px, barevné schéma podle motivu a tisk se zachováním formulářů. |
| W3-1 a W3-2 · `0518a19` | Řádkové menu týmu od 1024 px, kontaktu a webu od 768 px podle dostupného místa. Posuvná zásuvka, zvýraznění sekce, zavření přes Esc nebo mimo nabídku a lupa pro stávající vyhledávání. |
| W3-4 · `43595f5` | Karty zakázek s odpovědnou osobou a řazením, skládané řádky katalogu, materiálu, týmu a auditu, odkazy ze SKU a kódu, plocha pro výběr a místo pro hromadné akce. Změnu testu popisuje [CHANGES.md](CHANGES.md). |
| W3-5 · `424c436` | Přehled nabízí novou zakázku, kompaktní statistiky a celé číslo i přechod stavu v aktivitě. Telefon ukazuje 8 událostí, po rozbalení 20. Na větších šířkách bylo vidět všech 20. |
| W3-6 · `426bbf8` | Aktuální krok se posune do záběru s přechodem na posuvných okrajích. Na telefonu je vidět pořadí kroku, akce v jedné řadě a popisky polí. Čísla mají desetinnou klávesnici, odkazy v tmavém režimu světlejší barvu. Karta součtu a mechanismus OOB zůstaly beze změny. |
| W3-7 · `5783998` | Zprávy jsou pod hlavičkou zákazníka. Na telefonu se e-mail zalamuje, úprava má popisek a stav s akcemi vlastní řádek. |
| W3-8 · `4bd66d4` | SLA při otevření ukáže poslední týdny. Kontrast číslic vychází od 5,36 do 16,36 ku jedné včetně obou variant šedých buněk. |
| W3-9 · `238c075` | Jen šest marketingových šablon přepisuje `main_class`. Sekce na 1920 px využily celou šířku, obsah má vlastní omezení. Sedm kritérií ERP má na telefonu vlastní bloky. Dlouhé nadpisy se na telefonu zalomí i v němčině. Právní šablony a `www_base` zůstaly beze změny. |
| W3-10 · `f520c24` | Čitelnější pomocné texty a mezera mezi heslem a GDPR v profilu. Širší kontejner aplikace a manifest zůstávají odložené. |

## Připomínky panelu

| Bod | Výsledek |
|---|---|
| P1 · `4c4ee4b` | Stavové štítky zůstaly na jednom řádku, výška 20 px. |
| P2 · `b6f8abe` | Téma a jazyky jsou v prvním řádku zásuvky. Na telefonu končil přepínač na souřadnici 113 px od horního okraje. |
| P3 · `7d10def`, `a76cc3b` | Jméno je pod jazyky a v prvním řádku účtu. V liště se ukáže, když se vejde. Druhý commit zachoval pravidlo pro velikost jména ověřované v testu dema. |
| P4 · `0d21591` | Profil, tým i odhlášení mají v nabídce každý 44 px na výšku. |
| P5 · `f1b6f2e` | Po otevření hledání byly na dotyku vidět 0 klávesových nápověd, na 1280 px s myší obě. |
| P6 · `8ea2f96` | Vytvoření je u názvu na kartách a v užších tabulkách, od 1280 px ve sloupci. |
| P7 · `c0cca4b` | Cena a jednotka na kartě katalogu tvoří jeden nezalomitelný údaj. |
| P8 · `2322b29`, `300d830` | Bez nadbytečného odsazení u řazení a bez zalomení krátkých záhlaví. Výška 44–47 px a nulový vnitřní přesah ve 48 kombinacích obou rolí, tří jazyků, čtyř šířek a seznamu s filtrem i bez něj. |
| P9 · `f04a59b` | Termín ukazuje ↕, po kliknutí ↑ a ↓. Oba směry zachovaly filtr Naceněno pro obě role na všech čtyřech šířkách. |

## Podklady a rizika pro další kolo

- [Snímky a měření](shots-after/) vznikly přes `shots2.py` na portu 8002 pro 375, 768, 1024, 1280 a 1920 px, tmavě také pro 375, 768 a 1280 px. Pro velikost dotykových prvků použijte [48 snímků výřezu](shots-touch/). Během celostránkové fotografie Chrome dočasně změnil `pointer: coarse` na jemný ukazatel. U tlačítka na přehledu jsem naměřil 44 → 36 → 44 px. U všech 48 výřezů zůstal dotyk aktivní po celou dobu.
- Na 375 px se u zakázky ve výrobě posunul jen obal kroků o 152 px, stránka zůstala nahoře. Množství a cena měřily 90 × 44 a 98 × 44 px. Mřížka SLA se otevřela na konci při posunu 279 px. Po výběru řádku odpovídala rezerva výšce hromadné lišty na všech šířkách postupně 117, 121, 65 a 65 px.
- Ověření proběhlo v systémovém Chrome se zapnutým sandboxem. Přepnutí portálu v hlavičce jsem simuloval doplněním odkazu v DOM na 1024 a 1280 px ve třech jazycích. Skutečná souběžná platformní relace, fyzický iPad a Safari zůstávají k ověření. Na serveru byly jediné POSTy přihlášení. Zápisy, autosave, potvrzení objednávky a upload jsem na něm nezkoušel.
- Po každém commitu následovalo sestavení Tailwindu a smoke. Průběžné běhy sdílely přihlašovací relace kvůli limitu přihlášení. Vygenerovaný `app.css` není součástí commitů. Po sloučení je potřeba CSS znovu sestavit a převzít dvě nové položky z [i18n-rwd.tsv](i18n-rwd.tsv). Do té doby se v cs/de zobrazí anglické „Step“ a „Show older“. Překlad „of“ už v katalozích je.

## Kolo 2 panelu (R1–R12)

Větev `improve/rwd-codex` vychází z `d1acaf0`. Commit `4ea302d` v této historii přesunul tři dokumenty. Ve výchozím CSS chyběly styly třetí vlny, proto jsem před měřením sestavil Tailwind z nezměněných zdrojů. Tím jsem reprodukoval výsledky panelu. R1 zahrnuje i obnovené styly třetí vlny. Po každé položce jsem znovu sestavil CSS a případný rozdíl přidal do jejího commitu.

### Měření na dotyku

Přihlášený vedoucí, čeština, světlý režim, port 8002. Měřil jsem `document.documentElement.scrollHeight` a horní okraj první zakázky přes `getBoundingClientRect().y` před snímáním, vždy s aktivním `pointer: coarse`. Výška výřezu byla 812 px na telefonu a 1 024 px na tabletu. Seznam zakázek byl bez filtrů.

| Metrika | Před kolem 2 | Po kole 2 | Rozdíl |
|---|---:|---:|---:|
| SLA, šířka 375 px | 2 988 px | 1 308 px | −1 680 px |
| Zakázky, šířka 375 px | 3 590 px | 3 046 px | −544 px |
| Katalog, šířka 768 px | 3 624 px | 1 936 px | −1 688 px |
| První karta zakázky, horní hrana řádku, 375 px | 610,5 px | 293 px | −317,5 px |
| První karta zakázky, začátek obsahu `[data-order-card]`, 375 px | 623 px | 305 px | −318 px |

### Změny a dílčí kontroly

| Bod | Výsledek |
|---|---|
| R1 | V mřížce SLA má připnutý sloupec zákazníka 144 px a týden 36 px. Výchozí posun uvnitř mřížky byl 371 z 371 px. Nejnovější týden zůstal viditelný. |
| R2 | Jinja spojovala dvě třídy do jediného názvu. Aktivní sekce má nyní modrý text na světle modrém pozadí v řádku i v zásuvce. Správa používá stejnou barvu jako sousední položky a zvýrazní se u svých podstránek. SLA a profil mají vlastní zvýraznění. |
| R3 | Při nedostatku místa se zmenší mezery a dlouhé jméno se zkrátí výpustkou. Na 1 024 px se vešlo celé jméno Pavel Horák v cs/en/de, i s přepínačem portálu doplněným pro kontrolu v DOM. |
| R4 | Katalog, materiál a tým zobrazují tabulku od 640 px. Ve všech 18 kombinacích tří stránek, tří jazyků a šířek 640 a 768 px byl přesah stránky i tabulky 0 px. |
| R5 | Na telefonu je Nová zakázka u nadpisu, exporty zůstaly viditelné pod ním. Filtr ukazuje počet aktivních podmínek včetně fronty. Při aktivním filtru se otevře. Změna směru řazení zachovala filtr Naceněno u obou rolí. |
| R6 | Karta odděluje číslo a stav, název, zákazníka s cenou a metadata. Nepřiřazeno zůstává čitelné. Pravý okraj všech cen byl na x = 342 px při šířce 375 px a x = 727 px při 768 px. Výběr má 44 × 44 px. Rezerva pod seznamem odpovídala výšce hromadné lišty 117, 121, 65 a 65 px. |
| R7 | Dva sloupce na telefonu, u týmu materiál přes celou šířku. Zkrácený počet konceptů. V cs/en/de byly popisky na jednom řádku a čísla vedle sebe ve stejné výšce na 375, 640, 768 i 1 024 px. |
| R8 | Přechod průhlednosti zasahuje jen horní část krokovače. Na 375 px byly vidět tři celé popisky, na 768 px všech osm. Ověřeno u konceptu, nabídky a výroby v cs/en/de. |
| R9 | Audit uvádí nejprve akci a entitu, pod nimi autora, roli a čas. Prázdný detail nezabírá vlastní řádek. |
| R10 | Hledání na dotyku má zavírací tlačítko 44 × 44 px. Po zavření se fokus vrátil na lupu. Ověřeno ⌘K na Macu a Ctrl K při simulaci Windows. Jméno, e-mail a odkazy v zásuvce mají stejný levý okraj. Viditelný popisek motivu odpovídal přístupnému názvu ve všech třech režimech. |
| R11 | Částky včetně měny drží pohromadě. První stav na stránce funkcí používá stejný klíč `Draft` jako aplikace. V cs/en/de se zobrazil KONCEPT, DRAFT a ENTWURF. Úpravu testů popisuje [CHANGES.md](CHANGES.md). |
| R12 | Při tisku mizí jen vnější hlavička a patička, obsahové zůstaly viditelné. Strom přístupnosti potvrdil oba směry řazení v odkazu na kartách. Při simulaci bez ResizeObserver a bez moderního posluchače MediaQueryList fungovaly hromadná lišta, aktivita při otočení, krokovač i posun SLA. Odstranil jsem nepoužívanou inicializaci pro staré ID motivu. |

### Ověření a omezení

- Každý běh `scripts/layout_smoke.py` na portu 8002 skončil kódem 1. Všech 372 vykreslených kombinací prošlo, hlavička měřila 57 px. Dalších 60 kontrol dostalo HTTP 404 na `/terms`, `/privacy`, `/dpa`, `/cookies` a `/imprint`. Na tomto serveru chybí údaje provozovatele.
- Samostatně jsem těchto pět stránek vykreslil přes ASGI s testovací identitou provozovatele. V Chrome prošlo všech 60 kombinací a 12 kontrol tisku DPA. Konfigurace serveru se nezměnila.
- Ověření proběhlo v systémovém Chrome se zapnutým sandboxem. Průběžné běhy sdílely přihlašovací relace. Jedinými POSTy na server byla přihlášení. Dotyk a starší rozhraní prohlížeče byly simulované.
- [i18n-rwd.tsv](i18n-rwd.tsv) obsahuje pět nových klíčů a dvě položky z první vlny úprav. Na této větvi chybí i překlady `Step` a `Show older`, ověřeno ve zdroji a na české stránce. Do převzetí TSV do katalogů zůstávají tyto řetězce anglicky. Soubory `app/locale/**` jsem neměnil.
- `uv run pytest -q` pouze proti `portal_codex_test` skončil s 1 165 úspěšnými testy a 15 varováními z knihovny slowapi. Dva testy byly přeskočeny kvůli nedostupným XSD pro POHODA a Money S3.
- `shots2.py 8002 docs-rwd/shots-after-r2` pořídil 256 snímků na 32 stránkách. Všech 256 hlaviček měřilo 57 px. Vodorovné přetečení bylo 0 i při porovnání se zadanou šířkou bez tolerance. Výchozí sada `shots-before` měla 30 přesahů ve 240 snímcích. Obě sady zachycují na `/terms` odpověď 404.
- `inventory_diff.py` proti `shots-before/inventory.json` vypsal `RESULT: OK`. Na 30 společných stránkách nezmizel žádný odkaz, formulář, pole, navigační položka ani popisek tlačítka. Snímky výřezů s aktivním dotykem včetně srovnání před a po jsou lokálně v `docs-rwd/shots-touch-r2/`. Obě sady snímků zůstávají mimo Git.
