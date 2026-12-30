"use client";
// The submit button of every workspace form (K-324, decision 0397). It reads its form's pending
// state with useFormStatus and stays disabled until the action returns, so a double click sends
// the form once. It must sit inside the <form> whose action it submits.
import type { ComponentProps } from "react";
import { useFormStatus } from "react-dom";
import { SwapLabel } from "@/components/SwapLabel";

export function SubmitButton({
  className = "btn",
  disabled,
  children,
  ...button
}: Omit<ComponentProps<"button">, "type">) {
  const { pending } = useFormStatus();
  return (
    <button
      {...button}
      type="submit"
      className={className}
      disabled={pending || disabled}
      aria-busy={pending || undefined}
    >
      {children}
    </button>
  );
}

/**
 * The label of a submit button that turns something on: it says so from the press (K-1228), and goes
 * back if the server refuses. `on` is what the page says.
 */
export function SubmitLabel({ off, done, on }: { off: string; done: string; on: boolean }) {
  const { pending } = useFormStatus();
  return <SwapLabel words={[off, done]} shown={on || pending ? done : off} />;
}
