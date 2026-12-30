import { Section } from "../components/Section";

const nums: [string, string][] = [
  ["1", "Postgres database (Supabase), 6 schemas"],
  ["198", "tables: core 100, app 46, ml 33, ingest 19"],
  ["191", "tables used by a use case"],
  ["211 + 46", "Alembic + Drizzle migrations"],
  ["145", "cron entries on the worker VM"],
  ["57", "run every minute (49 hour-long pollers)"],
  ["20 + 2", "live + catch-up database slots"],
  ["57", "fast adapter packages"],
  ["~47", "states via Open States, every 6 h in session"],
  ["1 req/s", "per host, shared across processes"],
  ["30 min", "job lease"],
  ["1-2-4-8-16", "minutes of backoff; dead after 6 attempts"],
  ["5 / 6–8 / 9", "priority: live / backlog / similarity"],
  ["< 60 s", "event to email target"],
  ["60 s", "edge HTML cache"],
  ["300 s", "data cache fresh; then stale-while-revalidate"],
  ["5 s", "statement timeout on web queries"],
  ["300 · 120", "requests/min per user · per IP"],
  ["80 · 53 · 74", "pages · API routes · public routes"],
  ["850 · 343 · 10", "Vitest files · ingest tests · Playwright journeys"],
];

export function Numbers() {
  return (
    <Section id="numbers" n={12} title="Numbers to remember" lead="Quote a number and you sound like you built it.">
      <div class="nums">
        {nums.map(([n, l]) => (
          <div class="n" key={l}>
            <div class="big">{n}</div>
            <div class="what">{l}</div>
          </div>
        ))}
      </div>
    </Section>
  );
}
