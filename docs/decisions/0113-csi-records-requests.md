# 0113 Committee sign-in data comes from records requests, not a crawl

- Date: 2026-11-26
- Task: K-22, K-24 (testimony record)

## Context

Spec section 2 lists Washington's Committee Sign-In (CSI) as a source of "official public pages", read hourly in session, to fill `core.testimony` and `core.testimony_counts` (section 18). The sign-in pages are on `app.leg.wa.gov`. That host's `robots.txt` is `Disallow: /` for every agent, so rule 12 forbids crawling it. Decision 0014 allows a robots exception only by owner decision, and the only exception so far is `wslwebservices.leg.wa.gov` (decision 0003), which carries no sign-in data.

There were two ways forward: add a robots exception for `app.leg.wa.gov`, or ask the legislature for the data. On 2026-11-26 the owner left the choice to the supervising session.

## Decision

1. **No robots exception for `app.leg.wa.gov`.** Kestrel does not crawl the CSI pages. The legislature has asked every crawler to stay off that host, and ignoring that on the source Kestrel depends on most would put its standing with that source at risk.
2. **K-22 goes ahead as a records request.** The owner sends one request to the House and one to the Senate, using the text below, with no fees authorized. Each request asks for three things:
   - the sign-in data for the 2025-26 biennium, as a file;
   - whether the chamber can supply it on a schedule, or allow automated access to the CSI pages at one request per second (rule 12);
   - the data **without individuals' names**: organization, position, and testifying or not for organization sign-ins, and only counts by position for individuals.
3. **Individuals' names never reach Kestrel.** Asking for counts keeps names out of the raw payload as well as the tables. That settles the raw-payload question that K-20 would otherwise have had to review: rule 3 stores every payload in R2, and rule 11 forbids storing an individual's name. If a chamber can only send records that include names, the owner decides before any of that file is stored.
4. **Until data arrives, the testimony panels say so.** The testimony record panel shows that no sign-in data is available and links to the legislature's own sign-in page (`core.civic_links`), as rule 10 requires. Nothing is estimated.
5. **An adapter is built only from a real file.** When a chamber answers, the adapter is written from the file it sends, with recorded fixtures (rule 14). If a chamber grants automated access instead, that grant is recorded here as the owner decision that decision 0014 requires before `app.leg.wa.gov` joins the exception list.

## Consequence

- K-24's testimony record waits on the chambers' answers. Cutoff warnings, fiscal notes (decision 0112) and the other K-24 features don't depend on it.
- The spec's "Hourly in session" timing only holds if a chamber grants automated access or a scheduled file.
- `docs/TASKS.md` K-22 stays open until both requests are sent. The owner records the dates sent and each chamber's tracking number here.

## Request text

Send each request through the chamber's own public records request page; the addresses are on leg.wa.gov. Fill in the bracketed fields before sending.

### To the Washington State House of Representatives, Office of the Chief Clerk

> Public records request
>
> Under the Public Records Act, chapter 42.56 RCW, I request the committee sign-in records held in the Legislature's Committee Sign-In system for House committee hearings in the 2025-26 biennium (January 13, 2025 to the date of this request).
>
> For each hearing item (committee, meeting date, and bill or topic), please provide:
> - for each person who signed in on behalf of an organization: the organization's name, the position marked (pro, con, or other), and whether the person asked to testify;
> - for people who signed in as individuals: the number who marked each position and the number who asked to testify, without names.
>
> I am not requesting individuals' names, addresses, phone numbers, or email addresses, and I ask that they be left out.
>
> I prefer an electronic file, such as CSV or a spreadsheet, sent by email. I do not authorize any fees. If the request would incur a fee, please contact me first with an estimate.
>
> I would also like to know whether the House can provide these records on a regular schedule during session, or permit automated access to the Committee Sign-In pages at no more than one request per second.
>
> Thank you,
> [Name]
> [Organization: Click Platforms LLC]
> [Email]

### To the Washington State Senate, Office of the Secretary of the Senate

The same text, with "House" changed to "Senate" in the first paragraph and in the last question.

## Sent

Both requests went out on 2026-11-30, with the text above and no fees authorized, from the owner's Gmail account.

- House: by email to House.PublicRecords@leg.wa.gov. Tracking number: not yet received.
- Senate: by email to Senate.PublicRecords@leg.wa.gov. Tracking number: not yet received.

The Legislature's records portal (`waleg.govqa.us`, one portal for both chambers) needs an account before it shows the form, so the requests went to each chamber's public records email instead. Each chamber has five business days to respond (RCW 42.56.520). Record each tracking number here when it arrives.
