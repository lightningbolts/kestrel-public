import { useEffect, useState } from "preact/hooks";
import { Architecture } from "./sections/Architecture";
import { Database } from "./sections/Database";
import { Downstream } from "./sections/Downstream";
import { EndToEnd } from "./sections/EndToEnd";
import { Hero } from "./sections/Hero";
import { Ingestion } from "./sections/Ingestion";
import { Numbers } from "./sections/Numbers";
import { QA } from "./sections/QA";
import { Queue } from "./sections/Queue";
import { Scheduling } from "./sections/Scheduling";
import { Tradeoffs } from "./sections/Tradeoffs";
import { WebApp } from "./sections/WebApp";
import { Worker } from "./sections/Worker";

const NAV: [string, string][] = [
  ["top", "Overview"],
  ["arch", "1. Architecture"],
  ["e2e", "2. End-to-end flow"],
  ["db", "3. Database"],
  ["worker", "4. Worker server"],
  ["sched", "5. Scheduling"],
  ["ingest", "6. Ingestion"],
  ["queue", "7. Job queue"],
  ["down", "8. Downstream workers"],
  ["web", "9. Web app"],
  ["tradeoffs", "10. Design trade-offs"],
  ["qa", "11. Interview Q&A"],
  ["numbers", "12. Numbers to remember"],
];

export function App() {
  const [notes, setNotes] = useState(true);
  const [active, setActive] = useState("top");

  useEffect(() => {
    document.body.classList.toggle("notes-off", !notes);
  }, [notes]);

  useEffect(() => {
    const io = new IntersectionObserver(
      (entries) => {
        const hit = entries.filter((e) => e.isIntersecting).sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top)[0];
        if (hit) setActive(hit.target.id);
      },
      { rootMargin: "-10% 0px -75% 0px" },
    );
    NAV.forEach(([id]) => {
      const el = document.getElementById(id);
      if (el) io.observe(el);
    });
    return () => io.disconnect();
  }, []);

  return (
    <>
      <nav id="toc" aria-label="Sections">
        <div class="brand">Kestrel</div>
        <div class="brand-sub">Architecture explorer</div>
        {NAV.map(([id, label]) => (
          <a key={id} href={`#${id}`} class={active === id ? "active" : ""}>
            {label}
          </a>
        ))}
        <label class="toggle">
          <input type="checkbox" checked={notes} onChange={(e) => setNotes(e.currentTarget.checked)} />
          Speaker notes
        </label>
        <button class="print" onClick={() => window.print()}>
          Print or save as PDF
        </button>
      </nav>
      <main>
        <Hero />
        <Architecture />
        <EndToEnd />
        <Database />
        <Worker />
        <Scheduling />
        <Ingestion />
        <Queue />
        <Downstream />
        <WebApp />
        <Tradeoffs />
        <QA />
        <Numbers />
        <footer>
          Built from the Kestrel repository (spec, schema.sql, crontab, and code) for interview preparation. Counts drift as the
          project grows; recount with the commands in docs/TECHNICAL_DEEP_DIVE.md before quoting them.
        </footer>
      </main>
    </>
  );
}
