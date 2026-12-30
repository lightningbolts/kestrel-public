-- Allowed forms.
-- The web app sets app.user_id with set_config(..., true) inside each transaction.
select set_config('app.user_id', 'x', true);
select set_config('app.user_id', coalesce(current_setting('app.x', true), ''), TRUE);
set local app.user_id = 'x';
set search_path = app, public;
