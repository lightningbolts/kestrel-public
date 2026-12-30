// The scene k1091-bulk-bar-waits.test.ts opens: a list's rows and its bulk bar, hydrated.
import { BulkBar } from "@/components/BulkBar";

const opts = (labels: string[]) => labels.map((label, i) => ({ value: String(i), label }));
const nothing = (async () => undefined) as never;

export function Rows() {
  return (
    <div className="bulk-zone">
      <table className="t bill-table" data-bulk-table="bulk-k">
        <thead><tr><th className="col-pick" /><th className="col-bill">Bill</th><th className="col-title">Title</th></tr></thead>
        <tbody>
          {Array.from({ length: 30 }, (_, i) => (
            <tr key={i}>
              <td className="col-pick"><label className="bulk-pick"><input type="checkbox" value={`i${i}`} form="bulk-k" data-bulk-row="" aria-label={`Select HB ${i}`} /></label></td>
              <td className="col-bill">HB {i}</td>
              <td className="col-title">Concerning energy storage siting</td>
            </tr>
          ))}
        </tbody>
      </table>
      <BulkBar form="bulk-k" action={nothing} ask={async () => ({})} owners={opts(["Unassign"])} grades={opts(["Support"])} holders={null} lists={opts(["Storage"])} />
    </div>
  );
}
