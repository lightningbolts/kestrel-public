# 0406 One-chamber legislatures, minor-party short forms, and place names on dashboards

## Context

The second website review (2026-12-01, K-334) found that the dashboards and civic tools treat
every legislature as two chambers with Democrats and Republicans: D.C. and Nebraska listed
"Passed both chambers" and "In second chamber", a repeated "Both chambers" row, and "To the
governor"; Puerto Rico's parties all read "P"; prose said "in United States" and the district map
crumb read "AZ".

## Decision

1. **Party short forms.** `partyLetter` (`lib/party.ts`) maps the party names Open States stores
   (Spanish for Puerto Rico: "Partido Nuevo Progresista", "Partido Popular Democrático", checked
   against the K-302 fixtures) and their English names to PNP, PPD, PIP, PD and MVC, and
   Vermont's Progressive Party to "Prog". The match ignores accents and case. Every one keeps the
   neutral color (`partyKey` is still "ind"); red and blue stay for R and D only (AGENTS.md
   section 8). Any other party keeps its first letter.
2. **One chamber.** `soleChamber` (`lib/stages.ts`) names a legislature's only chamber when it
   has one besides joint committees. Then:
   - the stage list leaves out "Passed origin chamber" and "In second chamber" (`stagesFor`);
   - `passed_both`, which the normalizer stores for passage in a one-house legislature
     (`pipeline/stage.py`), reads "Passed the Council" / "Passed the Legislature";
   - the dashboard's stage chart drops a two-chamber stage only when its count is zero, so a
     wrongly staged bill is still counted and linked;
   - the bipartisan table has no all-chambers row, and the pace chart's caption says "passed the
     legislature";
   - the civic deadlines table names the one chamber instead of "Both".
   D.C.'s `to_executive` stage reads "To the Mayor" everywhere `stageLabel` is used.
3. **No party.** When the makeup panel shows no member with a party (Nebraska) or none in a major
   party (Puerto Rico), an empty bipartisan panel gives the map's existing reason
   (`COPY.blank.reasons.*_cosponsor`) instead of "Sponsor records are not available".
4. **Place names.** `placeName` (`lib/congress.ts`) is the prose name: "the United States", "the
   District of Columbia", otherwise the jurisdiction's name. `placeLabel` is the same place for a
   crumb, without the article ("Congress", "District of Columbia", "Arizona").
5. **Figure titles.** A figure page's title leaves out its label when the measure words already
   hold every word of it ("0 bills acted on in the last seven days"), comparing words in lower
   case, with 4, 7 and 30 spelled out and a plural s ignored.
6. **District map blanks.** A district with no figure shows an em dash; each column's reasons are
   printed once under the table, and the cell keeps the reason on hover.
7. **Dates.** The Census estimate date is `POPULATION_DATE` (`lib/map/copy.ts`), written with
   `formatDate`: "Jul 1, 2025" (decision 0038).

## Consequence

A legislature's chamber count, not its abbreviation, decides the stage words, so a new
one-chamber legislature needs no code. The figure page names the stage from the figure alone and
cannot tell a one-chamber legislature yet: its title for D.C.'s `passed_both` figure still reads
"Passed both chambers" until `figurePage` returns the chamber count (follow-up).
