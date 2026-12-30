-- Deliberate violations for scripts/checks/tests/test_set_config.py.
set session app.user_id = 'x';
alter role kestrel_web set app.user_id = 'x';
select set_config('app.user_id', 'x', is_local);
