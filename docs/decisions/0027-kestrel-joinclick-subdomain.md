# 0027. The site runs on kestrel.joinclick.co

## Context

Kestrel needs a public address for the web app, for the crawler's User-Agent (AGENTS.md rule 13), and for alert email. Click Platforms LLC already owns joinclick.co, and its DNS zone is on the same Cloudflare account as the `kestrel-web` Worker. Buying a separate domain is not needed for the pilot.

## Decision

- The web app is served at `kestrel.joinclick.co`. `apps/web/wrangler.jsonc` declares it as a Worker custom domain, so the first deploy creates its DNS record and certificate.
- `KESTREL_BOT_DOMAIN` is `kestrel.joinclick.co`. The crawler's info page is `/bot`, a public route.
- Email is sent from `kestrel.joinclick.co` through Resend. The DNS records are on the subdomain only: DKIM `resend._domainkey.kestrel`, the return-path CNAMEs `send.kestrel` and `rsend.kestrel`, and a DMARC record at `_dmarc.kestrel` (`p=none`). The joinclick.co root records, including its mail forwarding, are unchanged. Resend's receiving MX record is not added; Resend's bounce MX sits on `send.kestrel` only.
- The crawler's contact address (`SCRAPER_CONTACT_EMAIL`) is `bot@kestrel.joinclick.co`. Cloudflare Email Routing receives it, with its MX and SPF records on `kestrel.joinclick.co` only, and forwards it to the Click Platforms Gmail inbox. Adding the subdomain also put Cloudflare's routing DKIM key at `cf2024-1._domainkey.joinclick.co`; the root MX records still point to Namecheap's forwarding, and Email Routing stays off for the root.

## Consequence

- The joinclick.co zone holds Kestrel records next to Click's. Removing them must not touch the root records.
- A move to a separate domain later changes `wrangler.jsonc`, `KESTREL_BOT_DOMAIN`, `EMAIL_FROM`, and the Resend domain.
- The worker server's `/etc/kestrel/worker.env` needs `SCRAPER_CONTACT_EMAIL=bot@kestrel.joinclick.co` and `KESTREL_BOT_DOMAIN=kestrel.joinclick.co` before live ingest runs.
- Mail to any other address at `kestrel.joinclick.co` is rejected, because only the `bot@` rule exists.
