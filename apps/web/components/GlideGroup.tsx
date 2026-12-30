"use client";
// A row of choices that is no menu, such as the question chips over the connections map (K-1031,
// decision 0902): one highlight slides between them for the mouse and the keyboard's focus.
import { useRef, type HTMLAttributes, type ReactNode } from "react";
import { useHoverGlide } from "@/lib/glide";

type Props = HTMLAttributes<HTMLElement> & { as?: "div" | "nav"; /** The choices, as a selector. */ items: string; children: ReactNode };

export function GlideGroup({ as: Tag = "div", items, className, children, ...rest }: Props) {
  const ref = useRef<HTMLDivElement>(null);
  useHoverGlide(ref, items);
  return (
    <Tag {...rest} ref={ref} className={`glide-group${className ? ` ${className}` : ""}`}>
      {children}
    </Tag>
  );
}
