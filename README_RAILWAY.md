# Railway deployment

This bot runs as a background worker process.

## Deploy from GitHub
1. Push this project to GitHub.
2. In Railway, create a new project.
3. Choose **Deploy from GitHub repo** and select this repo.
4. In the service Variables tab, add:
   - DISCORD_TOKEN
   - DISCORD_CHANNEL_ID
   - ODDS_API_KEY
   - any optional tuning variables from `.env.example`
5. Railway should detect the `Procfile` and run:
   - `python odds_discrepancy_bot.py`
6. Open the deploy logs and confirm the bot says it logged in.

## Notes
- Keep this as a worker/background service.
- Do not commit your real `.env` file.
- If you want fewer alerts, increase `PRICE_GAP_CENTS` and `LINE_DIFF_POINTS`.
