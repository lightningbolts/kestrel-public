// The K-795 chat dialog's own words: the sidebar toggle and the one collapsed steps row. Neon
// writes the final prose; these are short placeholders marked for the copy pass.
export const DIALOG_COPY = {
  // COPY: Neon
  limited: "Limited",
  welcome: "What do you want to know?",
  sidebar_show: "Show saved chats",
  // COPY: Neon
  sidebar_hide: "Hide saved chats",
  /** K-1027: at 768 px and below, keep the chat in a small bar. */
  minimise: "Minimize",
  // COPY: Neon
  worked_one: "Worked through 1 step",
  // COPY: Neon
  worked: "Worked through {count} steps",
  // COPY: Neon
  working_one: "Working... 1 step",
  // COPY: Neon
  working: "Working... {count} steps",
  // K-798: turn management, copy, export, and shortcuts.
  // COPY: Neon
  regenerate: "Regenerate",
  // COPY: Neon
  edit: "Edit",
  // COPY: Neon
  editing: "Editing your last message. Esc cancels.",
  // COPY: Neon
  copy: "Copy",
  // COPY: Neon
  copied: "Copied",
  // COPY: Neon
  copy_failed: "Copy failed",
  // COPY: Neon
  copy_code: "Copy code",
  // COPY: Neon
  export: "Export",
  // COPY: Neon
  shortcuts: "Keyboard shortcuts",
  // COPY: Neon
  shortcut_toggle: "Open or close Ask Kestrel",
  // COPY: Neon
  shortcut_new: "New chat",
  // COPY: Neon
  shortcut_previous: "Previous chat",
  // COPY: Neon
  shortcut_next: "Next chat",
} as const;

/** The Markdown export's own headings (K-798). */
export const EXPORT_COPY = {
  // COPY: Neon
  date: "Exported",
  // COPY: Neon
  you: "You",
  // COPY: Neon
  assistant: "Ask Kestrel",
  // COPY: Neon
  sources: "Sources",
} as const;

/** The saved-chat list's search, pin, and undo words (K-798). Neon owns the final prose. */
// COPY: Neon
export const CHAT_TOOLS_COPY = {
  pinned: "Pinned",
  recents: "Recents",
  actions: "Chat actions",
  search_label: "Search chats",
  search_clear: "Clear search",
  searching: "Searching...",
  search_short: "Keep typing to search.",
  search_empty: "No chats match.",
  search_failed: "Could not search chats.",
  pin: "Pin",
  unpin: "Unpin",
  pin_failed: "Could not pin this chat.",
  deleted: "Chat deleted.",
  undo: "Undo",
} as const;
