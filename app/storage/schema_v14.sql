-- Schema v14: bounded reason codes for commit-search task outcomes.
ALTER TABLE commit_search_tasks ADD COLUMN last_error_code TEXT;
