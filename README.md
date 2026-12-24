# sarkar-vc-soundboard

Private multi-account Telegram VC soundboard bot with silent Auto-Follow, encrypted session storage, and inline button controls.

## Deploy to Heroku

[![Deploy to Heroku](https://www.herokucdn.com/deploy/button.svg)](https://heroku.com/deploy?template=https://github.com/sksahnawaj11-art/sarkar-vc-soundboard)

> Note: Deploy to Heroku button sirf **Public** repository par directly kaam karta hai. Repo **Private** rakhne par Heroku dashboard ke **Deploy -> GitHub** option se deploy karein.

## Required Config Vars

- `API_ID` — my.telegram.org se
- `API_HASH` — my.telegram.org se
- `BOT_TOKEN` — @BotFather se
- `OWNER_ID` — Aapka Telegram numeric User ID
- `MONGO_URL` — MongoDB Atlas URI
- `FERNET_KEY` — Termux command se generate ki hui Fernet key
- `LOG_CHANNEL` — Private log channel ID (`-100...`, bot ko admin rakhein)
