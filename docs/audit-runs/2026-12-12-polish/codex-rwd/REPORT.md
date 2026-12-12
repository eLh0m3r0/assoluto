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
