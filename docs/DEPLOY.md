# Deploying MANU Code Atlas

There are two ways to put Atlas online. Pick by what visitors should be able to do.

| | Vercel: read-only demo | Render / Railway / VPS: full app |
|---|---|---|
| Landing page and the demo project | yes | yes |
| Upload a ZIP, scan, rescan | no | yes |
| Keeps your projects between visits | not needed | yes (persistent disk) |
| Who can open it | anyone with the link | only people with the access token |
| Cost | free tier | a small paid instance (Render needs one for a disk) |

Vercel cannot run the full app: a Vercel function has no background worker, no permanent disk
(the database would be wiped), and a time limit per request.

---

## A. Vercel: read-only demo

Commands are for Windows PowerShell, from the `atlas` folder with `.venv` active.

### 1. Build the demo files (again whenever you change CSS, JS, images or the scanner)
```powershell
python deploy/build_vercel.py
```
This scans the demo project into `deploy/demo.sqlite3`, exports its documentation into `deploy/demo_exports/`,
and copies all static files into `public/static/` (served by Vercel's CDN).

### 2. Push to GitHub
```powershell
git init
git add .
git commit -m "MANU Code Atlas"
git branch -M main
git remote add origin https://github.com/YOUR_USER/YOUR_REPO.git
git push -u origin main
```
Check with `git status` that `.venv` and `atlas_data` are **not** listed, and that `public/static` and `deploy/demo.sqlite3` **are**.

### 3. Import on Vercel
1. vercel.com -> Add New -> Project -> import the repository.
2. Framework Preset: **Other**. Leave build and output settings empty.
3. Environment variable (recommended): `ATLAS_SECRET_KEY` = a long random text
   (`python -c "import secrets; print(secrets.token_urlsafe(50))"`).
4. Deploy, then open `https://YOUR_PROJECT.vercel.app/`.

For your own domain add `ATLAS_ALLOWED_HOSTS=atlas.example.com`.

### How it works
| File | Role |
|---|---|
| `vercel.json` | Sends every request to `api/index.py`, except files that exist in `public/` |
| `api/index.py` | Copies the demo database to `/tmp`, turns on read-only mode, exposes the app as `app` |
| `deploy/demo.sqlite3` | The scanned demo project |
| `public/static/` | CSS, JS, fonts and images from `build_vercel.py` |
| `ATLAS_READ_ONLY=1` | Set by `api/index.py`. Blocks uploads, scans, settings, layouts and exports; no token needed |

---

## B. Full app on Render (or any Docker host)

1. Push the repository to GitHub (step A2; `public/` and `deploy/` are not needed but do no harm).
2. render.com -> New -> **Blueprint** -> pick the repository. Render reads `render.yaml`:
   a Docker web service with a 2 GB disk at `/data`.
3. After the first deploy, open the service's **Environment** tab and copy the generated `ATLAS_ACCESS_TOKEN`.
4. Open `https://YOUR_APP.onrender.com/?token=THAT_VALUE` once per browser.

Anyone without the token gets "Access token required". Keep the token private: whoever has it can upload code.

Other Docker hosts (Railway, Fly.io, a VPS) use the same `Dockerfile`. Give it:

| Variable | Value |
|---|---|
| `ATLAS_ACCESS_TOKEN` | a long random text; it is the password in the link |
| `ATLAS_ALLOWED_HOSTS` | your domain, e.g. `atlas.example.com` |
| `ATLAS_CSRF_TRUSTED_ORIGINS` | `https://atlas.example.com` |
| `ATLAS_SECRET_KEY` | a long random text |
| `PORT` | set by most hosts; defaults to 8642 |

and a persistent volume mounted at `/data`.
