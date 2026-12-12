# Opus — vlastní rychlé poznámky (před čtením obou review)

Slouží jako kontrola při hodnocení: co z toho oba hodnotitelé zachytí?

> **Po přestavbě CSS (2026-12-12 13:10):** commitnutý `app.css` byl z července
> (produkce si ho staví v Dockeru — tam vada není). Body 2 a 3 byly artefakt
> starého CSS. Bod 1 platí dál a navíc na 768 px **tabulka zakázek přetéká**
> (sloupec „Termín" uříznutý, názvy lámané po slovech) — 768 je nejslabší šířka.
> Seed/test: přestavět `app.css` a commitnout, ať lokální vývoj a screenshoty
> odpovídají produkci.

1. **768 px: horizontální přetečení celé stránky** — horní navigace (8 položek
   + uživatel + přepínač tématu + jazyky) se nevejde, screenshot má ~1007 px
   šířky. `app-orders-768.png`.
2. **768 px: seznam zakázek ukazuje jen sloupec „Název"** — číslo, stav,
   zákazník, částka, termín zmizí (sloupce skryté pod `lg`, mobilní karty jen
   pod `sm`/`md`). Tablet je tak nejhorší ze všech šířek. `app-orders-768.png`.
3. **375 px: tabulka položek v detailu zakázky přetéká** — sloupce cena/celkem
   uříznuté, popis zalomený po jednom slově. `app-order-detail-375.png`.
4. **375 px: dashboard „Poslední zakázky"** — číslo zakázky se láme na
   `2026–` / `000140`. `app-dashboard-375.png`.
5. **„Poslední aktivita"** usekne právě to podstatné (číslo/název zakázky);
   na mobilu 20 řádků zabírá většinu stránky.
6. Dashboard: karta s hodnotou „0" (Potvrzeno bez slíbeného termínu) má stejnou
   váhu jako akční karty — na mobilu zbytečně scrolluje.
7. Detail zakázky na mobilu: tlačítka „Upravit / Objednat znovu / PDF" nad
   textem „Zákazník:" — chybí vizuální skupina; stepper stavů se usekne
   („Ve vý…") bez náznaku, že jde posouvat.
