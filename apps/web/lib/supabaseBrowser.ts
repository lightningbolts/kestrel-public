// The browser's Supabase client, for client components' event handlers only. next.config.ts leaves
// this file out of the server build, which would otherwise carry a second copy of the whole
// library that never runs there (K-970). Server code uses lib/supabase.ts.
export { createBrowserClient } from "@supabase/ssr";
