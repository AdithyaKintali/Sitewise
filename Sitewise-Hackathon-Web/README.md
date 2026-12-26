# Sitewise hackathon website

Use the separate Private-Sitewise-Setup.sql in a NEW Supabase project before starting the website. Keep the SQL and local backup out of GitHub. It imports the current workspace and earlier archive in one transaction. Existing sitewise schemas are rejected.

In Supabase Authentication, create confirmed email/password users. Run one statement per account in SQL Editor, replacing each example with that user's actual email. Use distinct users.

```sql
select sitewise.link_account('admin','admin@example.com');
select sitewise.link_account('patel','contractor@example.com');
select sitewise.link_account('asha','supervisor@example.com');
select sitewise.link_account('ravi','worker@example.com');
```

Deploy this folder at the root of a private repository on Render as a Python 3 Web Service.

Build with `pip install -r backend/requirements.txt`

Start with `python -m uvicorn server:app --host 0.0.0.0 --port $PORT`

In Render Environment set SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY and SITEWISE_DATABASE_URL from the same new project. Use the session pooler URI with the URL-encoded database password and SSL enabled. Keep voice and AI credentials unset. Separate telephony is excluded.

Check /api/accounts returns []. Choose Log in and use the admin account. Open /archive in the same tab. Return to / for the active project. The archive is a read-only snapshot, separate from current assignments. For role switching, use separate browser profiles or sign out first. Use sample records and photos only.
