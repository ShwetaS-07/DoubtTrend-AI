# Running and deploying DoubtTrend

## Local production-style run

1. Use `.env.example` as a variable checklist and set the values in your shell or hosting service configuration. The application does not automatically load `.env` files; do not commit credentials.
2. Generate a persistent key with `python -c "import secrets; print(secrets.token_hex(32))"` and set it as `FLASK_SECRET_KEY`.
3. Configure `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, and the optional SMTP login values. Email verification, password recovery, email changes, and announcement notifications require working SMTP.
4. Set `PUBLIC_BASE_URL` to the URL users will access. Password reset and teacher invitation links use this configured origin.
5. Install the project dependencies and start with Waitress:

   ```powershell
   .\venv\Scripts\python.exe -m pip install -r .\academic_doubt_analyzer\requirements.txt
   $env:APP_ENV = 'production'
   $env:FLASK_SECRET_KEY = '<persistent-random-secret>'
   $env:PUBLIC_BASE_URL = 'https://your-domain.example'
   .\venv\Scripts\waitress-serve.exe --listen=127.0.0.1:5000 app:app
   ```

The application currently supports SQLite databases. Choose a persistent SQLite path and back up that file as part of deployment operations.

Place a TLS-enabled reverse proxy in front of Waitress for an internet-facing deployment. Production mode trusts one proxy's forwarded client-IP and HTTPS headers, so keep Waitress bound to localhost and configure the proxy to overwrite forwarded headers. Production mode requires a persistent secret and marks session cookies secure. Do not enable Flask debug mode in production.

## Sample data and tests

`seed_demo_data.py` adds disposable teacher/student accounts and example DBMS content. It requires all three safeguards: `APP_ENV=development`, `DEMO_DATA_ALLOWED=true`, and the `--confirm` flag. It prints randomly generated passwords once and refuses to run against non-SQLite databases. Check `DATABASE_URL` carefully before enabling it. For an isolated, in-memory demo run:

```powershell
$env:APP_ENV = 'development'
$env:DEMO_DATA_ALLOWED = 'true'
$env:DATABASE_URL = 'sqlite://'
.\venv\Scripts\python.exe .\seed_demo_data.py --confirm
```

For a persistent local demo, set `DATABASE_URL=sqlite:///academic_doubts.db` instead; it will add records and does not delete existing data. `seed_db.py` seeds only sample doubts.

Run tests with:

```powershell
.\venv\Scripts\python.exe -m unittest discover -s tests
```
