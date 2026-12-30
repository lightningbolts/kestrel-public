const paths = {
  expand: "M2 6V2h4M10 2h4v4M14 10v4h-4M6 14H2v-4M2 2l4 4M14 2l-4 4M14 14l-4-4M2 14l4-4",
  check: "m3 8 3 3 7-7",
  warning: "M8 2 15 14H1zM8 6v4M8 12v.2",
  edit: "M3 11 11.5 2.5l2 2L5 13l-3 1zM10 4l2 2",
  search: "M11.5 7a4.5 4.5 0 1 1-9 0 4.5 4.5 0 1 1 9 0M10.5 10.5l3 3",
  more: "M3 8h.3M8 8h.3M13 8h.3",
  retry: "M13 6a5.3 5.3 0 1 0 0 4M13 2v4H9",
  send: "M8 14V2M3 7l5-5 5 5",
  stop: "M4 4h8v8H4z",
  close: "m4 4 8 8M12 4l-8 8",
  trash: "M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.7 8.5h5.6l.7-8.5M7 7v4M9 7v4",
};

export function ChatIcon({ name }: { name: keyof typeof paths }) {
  return (
    <svg viewBox="0 0 16 16" width={18} height={18} stroke="currentColor" strokeWidth={name === "more" ? 2 : 1.5}
      fill={name === "stop" ? "currentColor" : "none"} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={paths[name]} />
    </svg>
  );
}
