"use client";
// The MCP server address with its Copy button (decision 0857). If the browser refuses the clipboard,
// the address is selected instead, ready to copy by hand.
import { Fragment, useRef } from "react";
import { copyToClipboard } from "@/lib/assistant/client/clipboard";
import { SwapLabel, useBrief } from "@/components/SwapLabel";

const WORDS = ["Copy", "Copied", "Selected"] as const;

export function CopyAddress({ address }: { address: string }) {
  const code = useRef<HTMLElement>(null);
  const [label, setLabel] = useBrief<string>("Copy", 1600);
  async function copy() {
    if (await copyToClipboard(address)) return setLabel("Copied");
    if (code.current) window.getSelection()?.selectAllChildren(code.current);
    setLabel("Selected");
  }
  return (
    <div className="api-a">
      {/* K-1046: a narrow box wraps the address after "//" and before each "." and "/", never inside a
          name. <wbr> adds no text, so a copy by hand is the address itself. */}
      <code ref={code}>
        {address.split(/(?<=\/\/)|(?=[./])/).map((part, i) => (
          <Fragment key={i}>
            {i > 0 ? <wbr /> : null}
            {part}
          </Fragment>
        ))}
      </code>
      <button type="button" className="btn" aria-live="polite" onClick={copy}>
        <SwapLabel words={WORDS} shown={label} />
      </button>
    </div>
  );
}
