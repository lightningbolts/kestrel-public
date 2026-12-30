// The middleware matcher as a regular expression, for the auth sweep test. Next requires
// middleware.ts to export `config` as a literal, so the pattern is written twice; the test
// reads middleware.ts and fails if they differ.
export const MIDDLEWARE_MATCHER = "/((?!_next/static|_next/image|favicon.ico).*)";
