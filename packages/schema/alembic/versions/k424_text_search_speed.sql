-- K-424 (decision 0482): a search reads the newest matching chunks from a window of the newest
-- chunks by version date, of all legislatures or of one. These indexes find the window's first date
-- (a backward, index-only read) and give the window's rows to a BitmapAnd with the GIN index.
-- Neither leads with latest: an index that hands the planner "every latest row" cheaply invites
-- a plan that tests each one's tsvector (decision 0482, measured).
-- Production's 1.04 million rows build each in seconds (a 340 MB heap read once); a build blocks
-- writes to the table (the index_text job, and the triggers' deletes) meanwhile, and no read.
create index bill_text_search_date on core.bill_text_search (version_date);
create index bill_text_search_session_date on core.bill_text_search (session_id, version_date);
