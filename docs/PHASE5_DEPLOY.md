# Phase 5: putting the three serving surfaces online

All three read one public file, the snapshot that `forecast.yml` writes every day.
None of them needs a key or a secret. Each step is a free tier signed in with
GitHub. **If any screen asks for a card or payment method, stop: that is not part of
this project.**

| surface | where it runs | reads |
|---|---|---|
| static page | GitHub Pages | `site/data/snapshot.json`, deployed with the page |
| API | Vercel Hobby (FastAPI) | snapshot on the `landing` branch |
| dashboard | Streamlit Community Cloud | snapshot on the `landing` branch |

## 1. GitHub Pages (one setting)

Repository **Settings > Pages > Build and deployment > Source: GitHub Actions**.
Nothing else. The next `forecast` run publishes the page at
`https://vijaykrishna11.github.io/gridpulse/`.

## 2. Vercel (FastAPI)

1. Sign in at vercel.com with GitHub and choose the **Hobby** plan.
2. **Add New > Project**, import `vijaykrishna11/gridpulse`.
3. Set **Root Directory** to `serving/vercel`. Leave the framework preset as detected
   (or *Other*); no build command and no environment variables are needed.
4. Deploy. Check `https://<your-project>.vercel.app/health`.

The function fetches one JSON file and caches it for 5 minutes, far inside the Hobby
limits (60 s timeout). Hobby is for non-commercial use, which this project is.

## 3. Streamlit Community Cloud (dashboard)

1. Sign in at share.streamlit.io with GitHub.
2. **Create app > Deploy a public app from GitHub**: repository
   `vijaykrishna11/gridpulse`, branch `main`, main file `serving/streamlit/app.py`.
3. Deploy. The app sleeps after 12 hours without visitors and wakes on the next visit.

After 2 and 3, send the two URLs so the README can link them.
