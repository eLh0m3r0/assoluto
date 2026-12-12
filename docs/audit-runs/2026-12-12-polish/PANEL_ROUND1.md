# Panel — kolo 1 (průběžné, po W3-12, W3-3, W3-1/2, W3-4)

Hodnotily dvě persony **úkoly v prohlížeči s emulací dotyku** (375 / 768 / 1024,
1280), verze „před" (`bef382f`, :8001) proti „po" (`improve/rwd-codex`, :8002), bez
znalosti plánu. Podrobnosti: `scratchpad/panel/foreman.md`, `client.md` + snímky.

Automatická brána před panelem: inventář odkazů / formulářů / polí / navigace
**OK (nic nezmizelo)**, vodorovné přetečení **30 → 0** stránek, hlavička 57 px na
všech šířkách.

| Persona | Verdikt | Veto |
|---|---|---|
| Jaroslav, vedoucí výroby (telefon v dílně, iPad) | PŘIJMOUT S ÚPRAVAMI | ne — vše nalezeno |
| Petra, nákupčí zákazníka (telefon, notebook) | PŘIJMOUT S ÚPRAVAMI | ne — vše nalezeno |

**Lepší:** tablet na výšku bez posouvání do stran (dřív každá stránka), materiál
a katalog na telefonu ukazují stav a cenu, odpovědná osoba v seznamu, hledání
lupou, menu na telefonu (Profil / Tým / Odhlásit hned viditelné), „(požadováno)"
u termínu, poznámka k DPH u potvrzení.

## Úpravy pro Codex (povinné před dalším kolem)

| # | Stránka · šířka | Problém | Váha |
|---|---|---|---|
| P1 | seznam zakázek · 1024 | štítky stavu se lámou uprostřed slova („Naceněn/o", „Ve/výrobě") | vadí — hlavní oprava |
| P2 | mobilní menu · 375×844 | jazyky a tmavý režim až pod spodním okrajem otevřeného menu; dřív hned vidět | vadí |
| P3 | hlavička · 768/1024 | jméno uživatele nahrazené jen iniciálou — na sdíleném iPadu není vidět, kdo je přihlášen | kosmetika/vadí |
| P4 | účetní dropdown · 768/1280 | „Profil" a „Můj tým" bez rozestupu, na dotyk těžko trefit | vadí |
| P5 | hlavička · dotyk | nápovědy „Ctrl K" / „Esc" nemají na dotykovém zařízení smysl | kosmetika |
| P6 | seznam zakázek · 768/1024 | zmizel údaj „Vytvořeno" — informace se nesmí ztratit (dát do karty / ponechat sloupec) | menší ztráta |
| P7 | katalog · 375 | „/ ks" se zalomí pryč od ceny | kosmetika |
| P8 | filtrovaný seznam · 375/768 | přerostlý pruh záhlaví tabulky | kosmetika |
| P9 | seznam zakázek · 1280 | sloupec „Termín" jde řadit, ale nic to neukazuje | kosmetika |

Už v plánu (W3-6, W3-9): stepper na telefonu uříznutý; srovnávací tabulka na webu
uříznutá vpravo.

Mimo rozsah designu (obě verze, návrh ke schválení provozovatelem): nahrávání
přílohy u zakázky „Ve výrobě" není v UI nabídnuto (jen do nacenění).
