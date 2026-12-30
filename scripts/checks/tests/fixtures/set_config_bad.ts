// Deliberate violations for scripts/checks/tests/test_set_config.py. Never imported.
await sql`select set_config('app.user_id', ${userId}, false)`;
await sql`select set_config('app.user_id', ${userId})`;
await sql`SET app.user_id = ${userId}`;
