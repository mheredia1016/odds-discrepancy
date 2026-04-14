# Odds Discrepancy Discord Bot

A Discord bot that scans The Odds API for big sportsbook discrepancies across featured markets and extra markets like props and alternate lines.

## Files

- `odds_discrepancy_bot.py` - main bot
- `requirements.txt` - Python dependencies
- `.env.example` - environment variable template

## What it does

- polls featured markets by sport
- polls extra markets event-by-event
- compares books for big price gaps
- compares books for better line differences
- posts alerts automatically to Discord
- includes sportsbook links when available from the API

## Setup

### 1. Create a Discord bot

- Go to the Discord Developer Portal
- Create a new application
- Add a bot
- Copy the bot token
- Invite the bot to your server with permission to send messages in your target channel

### 2. Get your Discord channel ID

- In Discord, enable Developer Mode
- Right-click the channel
- Copy Channel ID

### 3. Get an Odds API key

- Sign up for The Odds API
- Copy your API key

### 4. Install locally

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

On Windows PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 5. Add your environment variables

Copy `.env.example` to `.env` and fill in your real values.

Example:

```env
DISCORD_TOKEN=your_real_discord_token
DISCORD_CHANNEL_ID=123456789012345678
ODDS_API_KEY=your_real_odds_api_key
```

### 6. Run the bot

```bash
python odds_discrepancy_bot.py
```

## GitHub instructions

### Create the repo

```bash
git init
git add .
git commit -m "Initial commit"
git branch -M main
git remote add origin YOUR_GITHUB_REPO_URL
git push -u origin main
```

### Important

Add a `.gitignore` so you do **not** upload your `.env` file.

Suggested `.gitignore`:

```gitignore
.venv/
__pycache__/
.env
```

## Recommended first settings

If alerts are too noisy:

- raise `PRICE_GAP_CENTS` to `35` or `40`
- raise `LINE_DIFF_POINTS` to `2.0`
- shorten `EXTRA_MARKETS` to only sports and props you care about
- lower `MAX_EVENTS_PER_SPORT_FOR_EXTRA` to reduce API usage

## Notes

- If a market is unsupported for a given event, the API may skip it or return an error for that event request.
- Some sportsbook links may be missing depending on bookmaker support.
- Extra markets use more API credits than featured markets.
