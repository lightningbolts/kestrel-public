// "Grouped by party" (design spec section 5): one row of squares per party, aye first, as a
// quick count check. Each square is a seat like the chamber view's (K-40): focusable and labeled,
// with the hover bubble, and a click or Enter opens the member's page when the member is known.
import { partyKey, PARTY_GROUPS } from "@/lib/party";
import { seatData, seatHref, type Seat } from "@/lib/seats";
import { SeatKeys } from "./SeatKeys";

function side(p: string | null): "aye" | "nay" | "out" {
  if (p === "aye" || p === "paired_aye") return "aye";
  if (p === "nay" || p === "paired_nay") return "nay";
  return "out";
}

const ORDER = { aye: 0, nay: 1, out: 2 } as const;

export function PartyGroups({ seats, label = "Seats grouped by party" }: { seats: Seat[]; label?: string }) {
  return (
    <SeatKeys label={label}>
      <div className="party-groups">
        {PARTY_GROUPS.map((g) => {
          const mine = seats
            .filter((s) => partyKey(s.party) === g.key)
            .sort((a, b) => ORDER[side(a.position)] - ORDER[side(b.position)] || a.name.localeCompare(b.name));
          if (mine.length === 0) return null;
          // The counts match the result box's party table: a paired vote is not a cast aye or nay,
          // though its square leans to the side it was paired on.
          const aye = mine.filter((s) => s.position === "aye").length;
          const nay = mine.filter((s) => s.position === "nay").length;
          return (
            <div key={g.key} className="party-row">
              <p>
                <span className={g.key}>{g.name}</span>: {aye} aye, {nay} nay, {mine.length - aye - nay} not voting
              </p>
              <div>
                {mine.map((s) => (
                  <span
                    key={s.key}
                    {...seatData(s)}
                    className={`sq ${side(s.position)}`}
                    tabIndex={0}
                    role={seatHref(s) ? "link" : "img"}
                  />
                ))}
              </div>
            </div>
          );
        })}
      </div>
    </SeatKeys>
  );
}
