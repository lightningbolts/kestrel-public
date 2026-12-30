# 0377 Puerto Rico sponsors through the people source's other names, and sponsor rows that name no sponsor

- Date: 2026-11-30
- Task: K-302. Extends decisions 0306 (one legislator matcher) and 0374 (Spanish family names). Keeps decision 0107 (merged people) as it is.

## Context

After K-299, 4,875 of Puerto Rico's 25,972 sponsor rows (18.8%) still had no person. They fall into three groups.

- **Members stored under a nickname.** openstates/people gives many Puerto Rico members the nickname they go by as `name` and `given_name` ("Rafy Santos", "Chino Roque", "Tatito Hernández"), while the bill sponsor lists print the legal name ("Rafael Santos Ortiz", "Axel Roque Gracia", "Rafael Hernández Montañez"). Decision 0374's Spanish-names rule needs a full first name to fit, and "Rafael" is not "Rafy". The same person file gives the legal name in `other_names` ("Rafael Hernández Montañez", "José E. Meléndez Ortiz") or in the URL of a profile on the legislature's own site or on Ballotpedia (`senado.pr.gov/rafael-santos-ortiz`, `ballotpedia.org/Reinaldo_Figueroa`).
- **Rows that name no sponsor.** The Open States Puerto Rico scraper puts a measure's status or event in the sponsor list ("Retirada por su Autor" 247 rows, "Nominado" 3, "Inspección Ocular: ..." 2), and a party delegation ("Miembros PNP" 691, "Miembros PPD" 194, "Miembros MVC" 1).
- **SUTRA's page title after a name**: "Rafael Hernández Montañez - Sistema Único de Trámite Legislativo" and two more.

## Decision

- **Other names.** The people imports (current and retired members) keep, for each person, the full names the file gives other than `name`, in a new table `core.person_other_names (person_id, name, source)`, replaced on each import as the roles are. Only the normalizer role writes it (rule 2). Two kinds of name are kept:
  - each `other_names` entry whose first name has two or more letters (source `other_names`). "R. Santos", "Santos, R." and "A.F. Roque" have only an initial, so they add nothing;
  - the name a profile URL's last path segment spells (source `profile_url`), when the host is ballotpedia.org or one of the legislature's own sites (`LEGISLATURE_HOSTS`; for now Puerto Rico's `senado.pr.gov` and `camara.pr.gov`, the only sites this task checked). The segment is percent-decoded and split on `-` and `_`. A leading title goes ("hon-migdalia-..."), and so does a later word that is the member's nickname ("axel-chino-roque-gracia" is "Axel Roque Gracia"). The name is kept only when every word is letters, the first word is two or more letters and is not the nickname, and the member's family name follows it, so `joe-joitocolon`, `reinaldo-reyfigueroa` and `index.cfm` give nothing. LinkedIn, Wikipedia and vendor copies of a chamber's site are not read.
  A person whose other names change counts as changed, so the import relinks the chamber's unlinked sponsors and casts in the same run (decision 0306).
- **Matching.** `Member` carries the first names of those other names, and `_firsts` includes them. Every form that reads a member's first names, the Spanish-names fallback among them, sees "rafael" for Rafy Santos. All of decision 0374 stands: an initial never decides in the Spanish-names fallback ("R. Santos Ortiz" links no one), and a name two people fit links neither. Family names are not taken from the other names: every legal name checked prints the stored family name first, which the Spanish rule already reads. `session_seats` and the vote-cast member loader read the names in the same query as the roles.
- **Non-sponsor rows.** The Open States reader (`sponsor_snaps`) drops a sponsor whose name is "Retirada por su Autor" (or "Retirado"), "Nominado", or one that starts "Inspección Ocular:", and cuts " - Sistema Único de Trámite Legislativo" from a name, before the snapshot is built (`legislators.sponsor_name`). These strings are Puerto Rico's alone, so the rule is not limited by jurisdiction in code.
- **"Miembros <party>" is stored, classed `entity = 'committee'`.** It is not dropped, because it says something true: the whole delegation of a party cosponsored the measure. It is a body, as a caucus or a delegation already is in `body_kind`, so the matcher never tries it as a person and coverage does not count it missing. `apps/web` does not read `entity` and shows `name_raw` for any sponsor with no person, so the bill page shows "Miembros PNP" as it does today. Widening the `entity` check for a new kind would add a migration and change nothing a reader sees.
- **Stored rows.** Migration `k302_pr_sponsor_names`, for Puerto Rico's jurisdiction only, deletes the stored rows of the dropped names, cuts the suffix from the stored rows (and deletes the suffixed row where the bill already stores the plain name of the same kind), and classes stored "Miembros XX" rows as committees. Without this, the next read of a bill would record each dropped or cut row as a removed sponsor and write a `sponsor.changed` event, which would be a false alert. The migration writes no event (rule 5). The catch-up relink after the deploy links the cut names.

### The two Migdalia González profiles are not merged

openstates/people has two profiles for Migdalia González (`ocd-person/a5036514-...`, Senate district 4 from 2021-01-01 to 2024-01-01, and `ocd-person/8b62caa9-...`, the same seat from 2021-01-02 to 2025-04-23). Ada García Montes, Héctor Santiago Torres and Vimarie Peña Dávila also have two retired profiles each. `people/merge_duplicates.py` (decision 0107) does not merge them, and is left that way:

- it repairs Washington profiles the WSLWS roster made with no outside id. A pair where both carry an Open States id is two people by its rule, because the source is the authority on who its ids are;
- a merge would not last. The people imports upsert by `ocd_person_id`, so the next import makes the deleted profile again with its roles, and the duplicate is back.

Rows that print these four people stay unlinked while both profiles are seated, as decision 0306 requires for a name two people fit. The fix is upstream: a merge of the two files in openstates/people. That is outside this repo and is not sent from here.

### Héctor G. González López is Gaby González

The task asked that "Héctor G. González López" not link to Gaby González. The source says they are one person. Gaby González's own file links to the Senate profile `senado.pr.gov/héctor-gabriel-gonzález-lópez`, lists the other name "H.G. González", and its Ballotpedia source is `Gabriel_Gaby_Gonzáles`. So the import stores "Héctor Gabriel González López" for the senator, and the printed name links to Gaby González in the 2025-2028 term by the full first name Héctor. That is decision 0374's rule kept, not broken: an initial still decides nothing. The K-299 test, whose roster has no other names, still gives no link. Rows of the 2021-2024 term find no one, because the senator held no seat then. Decision 0374 listed "Héctor González López" among members the import had not stored; that was wrong.

## Consequences

- Production relinks after the deploy, from the people import or the catch-up command; that run is not part of this task. With the recorded fixtures, 0 of the 7 printed legal names checked linked before this change and all 7 link after.
- Members whose file gives no legal name stay unlinked, as do the four duplicated retired members above.
- Another state can add its legislature's hosts to `LEGISLATURE_HOSTS` when its profile URLs spell names. Ballotpedia URLs are read for every state, and a member's other first names now fit that member in every state, under the same one-fit rule as every other form.
