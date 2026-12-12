# Zadání — „Polish review" (2026-12-12)

## Proč

Assoluto je v ostrém provozu. Používají ho **jedna až dvě firmy, které na
něm denně závisí a jsou spokojené**. Cílem tohoto kola je produkt
**vyleštit**: aby vypadal a působil profesionálněji, aby měl méně
drobných nedokonalostí a aby **výrazně lépe fungoval na různých
zařízeních** (telefon v dílně, tablet, notebook, velký monitor).

Cílem **není** měnit, jak aplikace funguje. Ten, kdo s ní pracuje každý
den, se po změně musí okamžitě zorientovat: stejná navigace, stejná
místa tlačítek, stejné pojmy, stejné workflow.

## Tvrdá omezení (porušení = nález se zahodí)

1. **Žádná změna chování ani workflow**, která by stávající uživatele
   zmátla: žádné přejmenování hlavních sekcí, žádné přesouvání
   navigace, žádné nové povinné kroky, žádné změny stavového automatu
   zakázky, notifikačního routingu (CLAUDE.md §18, §19) nebo billingu.
2. **Žádné migrace, které mění nebo mažou existující data.** Přidat
   sloupec s defaultem je OK jen s dobrým důvodem.
3. **Žádné mutující požadavky na produkci** (assoluto.eu). Produkci jde
   jen číst. Pro proklikávání slouží lokální server (viz níže).
4. **Během review se neupravuje kód.** Výstup je jen zápis do souboru.
5. Platí všechny konvence v `CLAUDE.md` (RLS, CSRF, `_t` vs `_`,
   `%%`, flash zprávy, explicitní commit před background taskem,
   demo guard u nových rout).

## Baseline

| | |
|---|---|
| Revidovaný commit | `bef382f` (`main` = `production` = běží na assoluto.eu) |
| Předchozí velký běh | [`2026-10-03-full`](../2026-10-03-full/) — viz `findings.md` a `FIXES.md`; T14 (DACH) vědomě odloženo |
| Od té doby | i18n kola 1–4, demo tenant (`/demo`), drobné UX opravy |

**Neopakovat** nálezy, které jsou v `2026-10-03-full/FIXES.md` označené
jako opravené, pokud nejsou zpět (`regressed`). Odložené věci (DACH,
Stripe ostrý provoz) nehodnotit, pokud nejde o polish.

## Perspektivy (multi-role tým)

Každý hodnotitel projde **všechny** role a u každého nálezu uvede, ze
které role pochází:

| Role | Na co se dívá |
|---|---|
| **ANA** — produktová analýza | Mezery v každodenních scénářích dodavatele i zákazníka: kde se uživatel zasekne, co musí dělat zbytečně ručně, kde chybí zpětná vazba. Jen drobná vylepšení, ne nové moduly. |
| **ARCH** — architektura & code health | Duplicity v šablonách / routerech, křehká místa, chybějící testy kolem kritických cest, výkon (N+1, zbytečné dotazy na seznamech). |
| **SEC** — bezpečnost | Authz / RLS / CSRF / upload / tokeny / hlavičky. Jen ověřené nálezy s evidencí. |
| **BIZ** — byznys logika | Částky, DPH, stavy zakázek, nabídky, termíny, limity plánů; invarianty, které kód porušuje. Webové sliby vs. realita. |
| **UX** — použitelnost & vizuální polish | Konzistence (tlačítka, mezery, typografie, ikonky, prázdné stavy, chybové hlášky), hierarchie informací, mikro-copy CS/EN/DE, dark mode, přístupnost (kontrast, focus, label, klávesnice). |
| **RWD** — zařízení (hlavní důraz tohoto kola) | Telefon 360–430 px, tablet 768–1024 px, notebook 1280–1440 px, široký monitor 1920 px+. Tabulky na mobilu, navigace na mobilu, formuláře a jejich klávesnice (`inputmode`, `autocomplete`), velikost dotykových cílů (≥ 44 px), přetékání, sticky prvky, tisk / PDF, orientace na šířku. Marketingový web i aplikace. |

## Evidence k dispozici

- Zdrojový kód (celé repo). Šablony: `app/templates/`, styly:
  `app/static/css/input.css` + `tailwind.config.js`, JS: `app/static/js/`.
- Screenshoty z lokálního serveru se seed daty v
  `docs/audit-runs/2026-12-12-polish/shots/` —
  `<stránka>-<šířka>[-dark].png` pro šířky 375, 768, 1280, 1920.
- Produkce `https://assoluto.eu` — jen čtení, veřejné stránky.

## Formát nálezu (povinný)

```
### <ROLE>-<n> — <titulek, jedna věta>
- Severity: P1 | P2 | P3
- Status vs 2026-10-03: new | persisted (<ID>) | regressed (<ID>)
- Evidence: `soubor:řádek` nebo screenshot + co přesně se tam děje
- Dopad: kdo to pocítí a jak
- Návrh: konkrétní, malá a bezpečná úprava
- Riziko změny pro stávající uživatele: none | low | medium   (high = nenavrhovat)
- Effort: S (< 2 h) | M (≤ 1 den) | L (> 1 den)
```

Severity: **P1** = uživatel přichází o data / peníze / čas nebo
bezpečnostní díra; **P2** = znatelně zhoršuje každodenní práci nebo
dojem; **P3** = kosmetika.

Pravidla: žádný nález bez evidence; nejistota se píše jako
`unverified`. Preferuj **10 kvalitních nálezů před 50 povrchními**.

## Povinná sekce navíc: RWD koncept

Na konci výstupu: **„Koncept pro zařízení"** — max. 1 strana. Jak by
měla aplikace a web vypadat na telefonu / tabletu / desktopu, aby to
byl skok na jinou úroveň, **ale beze změny informační architektury**
(stejné sekce, stejné pořadí, stejné pojmy). Konkrétně: navigace na
mobilu, tabulky → karty?, formuláře, detail zakázky, akční lišty,
typografická a spacingová škála, breakpointy. Uveď, co by měnil v
`input.css` / sdílených partials, aby se změna propsala všude
najednou.

## Výstup

Jeden soubor Markdown do `docs/audit-runs/2026-12-12-polish/`:
`fable.md` (Fable) nebo `codex.md` (Codex / GPT-6.3 Astra). Začni
krátkým shrnutím (5 odrážek), pak nálezy seřazené podle severity, pak
RWD koncept.
