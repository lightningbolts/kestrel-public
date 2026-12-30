# 0369 Free sources and free API keys are approved in advance

- Date: 2026-11-29
- Task: none (an owner decision)

## Context

AGENTS.md rule 1 and spec section 1 allowed only keyless sources, plus a free key that a
legislature issues itself (decision 0045). Rule 1 also said to ask before adding any source
other than an official legislature's own free vote or bill source (decision 0092). New free
sources kept waiting on the owner, and some useful free APIs need a key from a third party,
for example a federal agency or an open-data portal.

The rule came from StatePulse, which called keyed APIs on every run, stored nothing raw, and
broke when they failed. The risk was depending on one source, not the key itself.

## Decision

On 2026-11-29 the owner approved, in chat: "Any data source that is free and doesn't violate
regulations can be pre approved," and then "allow free third-party keys too."

- Any free source may be added without asking when its terms, its `robots.txt`, and the law
  allow our use, including showing the data on a public site, and it honors AGENTS.md rules 11
  to 14 (no individuals' testimony names, the rate limit, the User-Agent, recorded fixtures).
- A free API key from any issuer is allowed when it costs nothing and our volume needs no paid
  tier. It lives only as a GitHub Actions secret in the `production` environment.
- A source whose key is missing, refused, or revoked is skipped, not failed. Raw payloads are
  stored first (rule 3), so losing a source costs freshness and nothing else.
- Still ask first for anything that costs money, or a source whose terms or the law forbid our use.
- The owner requests each key and enters it as a secret. Agents never sign up for a key or
  type one in.

## Consequence

New sources no longer wait for approval. Each PR that adds a keyed source names the key's
secret, its issuer, the terms that allow our use, and shows the skip when the key is absent.
