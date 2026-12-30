# 0293 Readable version labels, other-session links, and sites that do not answer

## Context

Open States gives some versions a file name as their note, and the normalizer stored it as the label. In production on 2026-11-28, 74,189 live Open States versions had a label like `1234.pdf` or `HB5348 SUB1 ENR.htm`: Montana 43,424, Puerto Rico 26,538, Oklahoma 2,591, West Virginia 1,553, Arizona 79, Hawaii 4. West Virginia files its amendments as versions too, named after the amendment file (`com_amends/HB5348 SGO AM 2-29.htm`).

A version link can also sit under another session's folder. West Virginia HB 5348 of 2024 showed a version from the 2026 folder. A read of production found that link on the 2026 bill, not the 2024 one, and found no live version whose folder year belongs only to a later session of the same jurisdiction; the guard below is for the case, not a current fix.

When a legislature's site did not answer at all (www.wvlegislature.gov in November 2026), each fetch waited for the 60-second timeout, failed, and was tried six times over about an hour, and every other version on the site did the same. The text page said "Kestrel is fetching" the whole time. The bill-text source line said "printed bill PDFs", which named no source.

`core.amendments` exists, but nothing in the Open States path writes it, and the spec gives no rule for turning an Open States version into an amendment row.

## Decision

1. **Labels.** The normalizer turns a file-name label into words (`kestrel_ingest/version_labels.py`): it drops the extension and turns underscores into spaces. A West Virginia amendment file becomes, for example, "Senate GOV committee amendment 1, adopted Feb 29" or "House floor amendment 1 (Funkhouser), adopted Mar 11", read from the folder and the file's own parts; a part it cannot read stays as written. Another state's file under an amendment folder gets "Committee amendment: ", "Floor amendment: " or "Amendment: " before the cleaned name. Kestrel invents no committee names and no dates.
2. **Amendments stay versions.** These rows stay in `core.bill_versions` with readable labels. Moving Open States amendments into `core.amendments` needs a rule the spec does not give, so it is left for a later decision.
3. **Other-session links.** A version is dropped when every year in its URL's folders is later than every year of the bill's own session, and each of those years belongs to another session of the same jurisdiction. An earlier year, an unknown year, or a year in no session keeps the version (a special session can file under the regular session's folder).
4. **Sites that do not answer.** A fetch that times out, is refused, or cannot resolve the host raises `SiteNotAnswering`, with the words "site not answering" in the job's error. The worker and the fleet then hold every other pending fetch from that host for 60 minutes, and the job fails for good on its second try instead of its sixth. The scheduled backlog queues such a version again one day after its job died; any other dead job still blocks the version until `--retry-dead`.
5. **The text page.** When the version's open job last got no answer, its held job says so, or its dead job died that way (including the error the worker wrote before these words), `/api/text-request` answers `not_answering`. The page stops waiting and says "The official site is not answering, so Kestrel cannot load the text of {label} now," with a link to the document on the official site.
6. **Source line.** Bill text is "the bill text on the Legislature's website"; a summary is "Kestrel's summary job, from the bill text on the Legislature's website".

## Consequence

The label change alters each affected bill's snapshot hash, so the next Open States run rewrites those bills and updates the labels in place. The version key is unchanged, so no version gets a new row and no event or alert fires. A version dropped by rule 3 gets `removed_at` on that run. No stored row is changed by hand. A site that comes back is fetched again within an hour for held jobs and within a day for dead ones.
