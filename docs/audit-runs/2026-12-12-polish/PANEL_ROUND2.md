# Panel hodnotitelů — kolo 2 (po celé vlně 3 týmu B)

Hodnoceno: `improve/rwd-codex` @ `2272c20` (:8002) proti `bef382f` (:8001), stejná data.
Dotyková emulace na ≤ 1024 px. Persony neznaly plán ani zdrojový kód.

Automatická brána (vlastní běh orchestrátora, ne čísla Codexu): inventář odkazů /
formulářů / polí / navigace **OK**, vodorovné přetečení **0** (výchozí stav 30).

| Hodnotitel | Model | Verdikt | Veto |
|---|---|---|---|
| Jaroslav, vedoucí výroby (telefon, iPad) | Opus | PŘIJMOUT S ÚPRAVAMI | ne |
| Petra, nákupčí zákazníka (telefon, notebook) | Opus | PŘIJMOUT S ÚPRAVAMI | ne |
| Lenka, kancelář, jen desktop 1280/1920 (nová persona: „ať to najdu, kde to bylo“) | Opus | PŘIJMOUT S ÚPRAVAMI | ne — na desktopu se nic nepřesunulo |
| Senior produktový designér (nezávislé hodnocení kvality) | Opus | PŘIJMOUT S ÚPRAVAMI, 6,5/10 na škále „opravené přetečení“ (5) → „jiná úroveň“ (10) | — |
| Code review (Fable) | Fable | sloučit po opravách | — |

Kolo 1: P1, P2, P4–P9 ověřeně opraveno; P3 částečně (iPad na šířku u personálu stále
jen iniciála).

## Skóre designéra (před → po)

| Oblast | Před | Po |
|---|:-:|:-:|
| Telefon 375 | 5 | 6,5 |
| Tablet 768/1024 | 5 | 7 |
| Desktop 1280/1920 | 7 | 7 |
| Vizuální konzistence | 6 | 6,5 |
| Tmavý režim | 7 | 7 |
| Hustota a hierarchie | 5 | 5,5 |
| Kontinuita pro stávající uživatele | – | 8,5 |
| Marketing | 7 | 7,5 |

## Už opraveno orchestrátorem (při sloučení)

- `app.css` sestaven a commitnut (Fable F-1, P1).
- Překlady „Step“ → Krok / Schritt, „Show older“ → Zobrazit starší / Ältere anzeigen
  (Fable F-2, všechny persony).
- Řazení podle termínu řadí podle data, které sloupec ukazuje (slíbený, jinak
  požadovaný) — Lenka: „vypadá to jako chyba řazení“ (`d1acaf0`).

## Úpravy kola 2 pro Codex (R1–R12)

| # | Stránka · šířka | Problém | Váha |
|---|---|---|---|
| R1 | SLA · 375 | **Regrese:** sloupec zákazníka 1 znak široký, jména svisle po písmenech, stránka 1 389 → 2 988 px | must |
| R2 | navigace · světlý režim, všechny šířky + zásuvka | aktuální sekce není vidět (`slate-100` na bílé); „⚙ Správa“ šedá, vypadá neaktivně | must |
| R3 | hlavička · 1024 personál | jen iniciála „P“ (P3 z kola 1) | must |
| R4 | katalog, materiál, tým · 768 | čitelná tabulka nahrazena 2× delším stohem | should |
| R5 | seznam zakázek · 375 | filtry + akce zabírají ~610 px, nad ohybem 1,3 zakázky; „Nová zakázka“ pod exporty; pseudo-záhlaví „NÁZEV“ nic neříká | should |
| R6 | karty zakázek · 375/768 | metadata jako jeden šedý proud, cena skáče, asymetrický okraj | should |
| R7 | přehled · 375 | tři stísněné dlaždice, popisky na 4 řádky, čísla mimo účaří | should |
| R8 | detail zakázky · 375 | maska krokovače ořezává popisky („oncept“, „Ve výrob“) | should |
| R9 | audit · 375 | buňky bez hierarchie, osiřelé „—“ | should |
| R10 | hledání, zásuvka, téma | overlay hledání bez zavíracího tlačítka na dotyku; „Ctrl K“ i na macOS; přepínač tématu jen ikona; nestejné odsazení jména / e-mailu v zásuvce | should |
| R11 | web · 375 / features | cena se láme „1 / 490 Kč“; první krok na /features „ROZPRACOVÁNO“, v aplikaci „Koncept“ | should |
| R12 | kód (Fable P3) | F-3 tisk skrývá i obsahové `<header>`; F-4 řazení v kartách neohlášené čtečce; F-5 nechráněné `ResizeObserver` / `MediaQueryList.addEventListener`; F-6 mrtvý `initThemeToggle` | should |

**Záměrně nepřijato** (mění orientaci nebo rozsah): přesun CSV/POHODA do skrytého
menu „⋯“, dvousloupcový detail zakázky na 1920, širší kontejner, skrývání
„Odpovídá: Nepřiřazeno“ (nepřiřazená práce je pro vedoucího informace — jen ztlumit).

Mimo design (pro provozovatele): nahrávání příloh u zakázky „Ve výrobě“ (obě kola,
obě dílenské persony).

Podklady: `scratchpad/panel/r2-*.md` + snímky (lokálně, necommitováno).

## Ověřovací kolo (po R1–R12)

| Hodnotitel | Výsledek |
|---|---|
| Senior designér (nová instance, nezávisle) | R1–R12 opraveno; **7,5/10** (kolo 2: 6,5). Našel 1 blokující regresi proti produkci, kterou kolo 2 přehlédlo: výběr cílového stavu v hromadné liště na telefonu široký 48 px (vidět jen „P“). A vedlejší účinek R1: SLA heatmapa na desktopu jen v levé polovině. |
| Code review (Fable) | **sloučit**; 0× P1, 1× P2 (G-1: filtr zakázek na desktopu závisel na JS), P3 G-2…G-10 |

Opraveno orchestrátorem po ověřovacím kole:

- `c691bda`:
  - výběr stavu v hromadné liště na telefonu přes celou šířku (343 px);
  - pevné šířky SLA jen na telefonu, na desktopu heatmapa opět vyplní kartu;
  - „Zavřít hledání“ místo „Uzavřít“.
- `5b19a8d`:
  - G-1: filtr je sourozenec `<details>`, na desktopu ho zobrazuje CSS a ověřeně je vidět i bez JS;
  - G-6: pracovní fronta filtr na telefonu nerozbaluje;
  - G-2 / G-7: zvýraznění Správy;
  - G-4: „—“ v auditu;
  - G-9: testy.

Skóre designéra (před → kolo 2 → ověření): telefon 5 → 6,5 → 7,5 · tablet 5 → 7 → 8 ·
desktop 7 → 7 → 7 · konzistence 6 → 6,5 → 7,5 · tmavý režim 7 → 7 → 7,5 · hierarchie
5 → 5,5 → 7 · kontinuita – → 8,5 → 8,5 · web 7 → 7,5 → 8.

Ponecháno jako známé drobnosti (neblokují):

- na 1024 px je mezi položkami menu menší rozestup;
- u zalomeného řádku metadat karty začíná druhý řádek tečkou „·“;
- na telefonu se pořadí tabulátoru u „Nová zakázka“ / exportů liší od vizuálního;
- Fable F-7, F-9, F-10, F-13, F-14, F-16 (úklid kódu bez dopadu na uživatele).

Srovnávací obrázky před/po: [compare/](compare/).
