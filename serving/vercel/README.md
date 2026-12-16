This branch holds data, not the API. The Vercel project's Root Directory is
`serving/vercel`, so Vercel reads this file on every push here; the setting
above tells it not to deploy the `landing` branch. The API deploys from `main`.
