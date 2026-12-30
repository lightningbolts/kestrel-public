// K-1098: the follow page says what each place's lobbying alerts cover, as the crontab reads it.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { LobbyingAlertNotes } from "@/components/LobbyingAlertNotes";
import { LOBBYING_PLACES, alertChoices, alertsWait, lobbyistPlace, placesNameBills } from "@/lib/follow/kinds";
import { targetPanel } from "@/lib/follow/panel";

const notes = (...places: string[]) =>
  renderToStaticMarkup(<LobbyingAlertNotes places={places} />).replaceAll("&#x27;", "'");

describe("the follow page's words on lobbying alerts", () => {
  it("says how often each place is read and what it gives", () => {
    expect(notes("oh")).toContain("Ohio: read weekly. The source gives reports three times a year, with the bills lobbied.");
    expect(notes("wa")).toContain("Washington: read every 10 minutes.");
    expect(notes("wa")).not.toContain("A state alerts");
    const both = notes("oh", "wa");
    expect(both).toContain("Ohio: read weekly.");
    expect(both).toContain("Washington: read every 10 minutes.");
    expect(notes("la")).toContain("Louisiana: read weekly. The source gives registrations only and names no bills.");
    expect(notes("ky")).toContain("Kentucky: not read on a schedule yet, so it sends no alerts.");
    expect(notes("id")).toContain("Idaho: read weekly.");
    expect(notes("zz")).toBe("");
  });

  it("offers a newly named bill only where a source names bills", () => {
    const events = (places: string[]) => alertChoices("org", placesNameBills(places)).map(([t]) => t);
    expect(events(["la"])).toEqual(["org.filing"]);
    expect(events(["la", "oh"])).toEqual(["org.filing", "org.bill"]);
    expect(events([])).toEqual(["org.filing", "org.bill"]);
    const setting = { on: true, events: ["org.filing", "org.bill"], channels: ["in_app"], cadence: "daily" } as const;
    const panel = targetPanel("org", { ...setting, events: [...setting.events], channels: [...setting.channels] }, { paid: false, slack: null, namesBills: false });
    expect(panel.eventChoices.map(([, label]) => label)).toEqual(["New lobbying filing"]);
  });

  it("holds back a lobbyist's alert only for a state with its schedule off", () => {
    expect(alertsWait({ kind: "lobbyist", target: "co-1" })).toBe(false);
    expect(alertsWait({ kind: "lobbyist", target: "id-1" })).toBe(false);
    expect(alertsWait({ kind: "lobbyist", target: "ky-x" })).toBe(true);
    expect([lobbyistPlace("pdc-1"), lobbyistPlace("lda-registrant-1"), lobbyistPlace("oh-1")]).toEqual(["wa", "us", "oh"]);
  });

  it("agrees with the crontab on every state's schedule", () => {
    const crontab = readFileSync(resolve(__dirname, "../../../infra/cron/crontab"), "utf8");
    const lines = [...crontab.matchAll(/^(# )?(\S+ \S+ \S+ \S+ (\S+)) .*lobbying\.states\.live (\w\w)/gm)];
    expect(lines.length).toBeGreaterThan(15);
    for (const [, off, , weekday, state] of lines) {
      const every = off ? null : weekday === "*" ? "daily" : "weekly";
      expect([state, LOBBYING_PLACES[state!]?.every]).toEqual([state, every]);
    }
  });
});
