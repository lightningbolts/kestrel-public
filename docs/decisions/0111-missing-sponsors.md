# 0111: Refill sponsors for states loaded before the reader read them

## Context

The Open States reader reads sponsorships since decision 0102. Eight states were loaded before
that (AK, AL, AR, AZ, MA, NJ, NY, NC): their bills have no sponsor rows in core, although the
dump has them (New York alone has 110,638). `--skip-done` leaves these states out, because each
has a succeeded run from this dump, and the only other path was a reload of each by hand.

## Decision

- `backfill --missing-sponsors` picks the states with a stored Open States bill that has no
  sponsor row while the dump lists a sponsorship for it (`sponsorless_states`), as
  `--missing-versions` does for versions (decision 0057). A bill another source also holds
  (Washington) is left out: it takes its sponsors from that source. A bill the dump lists no
  sponsor for never picks its state, so a refilled state is not picked again.
- The picked states are rerun as usual. Each such bill's stored hash predates sponsors, so it
  is rewritten as a backfill, with no events (rule 5), and gets its sponsors.
- `k03-backfill.sh --relink` passes `--missing-sponsors` with `--unlinked` and
  `--missing-versions`, so `k03-relink` refills these states after the load ends. It also
  passes `K03_SESSION_WORKERS`, as the load does (decision 0106).

## Consequence

The relink after this dump rewrites every bill of the eight states, about 80,000, at the
loader's speed. A state picked by more than one of the three flags runs once.
