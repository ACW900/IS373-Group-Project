# Deploying the Coverage Checker to coverage.trifffling.com

Same model as Dylan's rag.trifffling.com. GitHub Actions tests the app, builds one image and smoke-tests that exact image. Only on `main` does it push the image to GitHub's container registry as `ghcr.io/acw900/is373-group-project:prod` and `:sha-<commit>`. The droplet pulls the image and Traefik routes HTTPS to it. GitHub never gets an SSH key to the server.

```text
push to main → CI: unit tests → docker build → smoke test (health, commit, page, search, non-root)
             → docker push :sha-<commit> and :prod   (uses the workflow's GITHUB_TOKEN, no stored secret)
droplet      → docker compose pull && up -d
Traefik      → https://coverage.trifffling.com → container port 8000 on network hosting-web
```

## One-time setup

**1. Make the image public (Alex, repo owner).** After the first push to `main`, go to github.com/ACW900 → Packages → `is373-group-project` → Package settings → Change visibility → Public. Until then the droplet can't pull without a login.

**2. DNS.** Done: `coverage.trifffling.com` has an A record pointing to the droplet (checked Dec 3, 2026).

**3. On the droplet** (over SSH as `dylanh`):

```bash
sudo mkdir -p /opt/coverage-checker/secrets && sudo chown "$USER" /opt/coverage-checker && cd /opt/coverage-checker
curl -fsSLO https://raw.githubusercontent.com/ACW900/IS373-Group-Project/main/coverage/compose.yaml
printf 'APP_HOST=coverage.trifffling.com\nTRAEFIK_NETWORK=hosting-web\n' > .env     # no secrets in here
sudo ss -ltn | grep -q ':8094 ' && echo "8094 is taken: change the port in compose.yaml" || echo "8094 is free"
```

**4. The Gemini key file.** The foundation build makes no Gemini calls yet, so an empty file is fine for now:

```bash
sudo touch secrets/gemini_api_key
sudo chown 10001:10001 secrets/gemini_api_key && sudo chmod 400 secrets/gemini_api_key && sudo chmod 700 secrets
```

When a feature needs Gemini, create a **separate key just for this app** in AI Studio, restrict it to the droplet's IP and the Generative Language API, and write it without it showing on screen:

```bash
read -rsp "Gemini key: " K && printf '%s' "$K" | sudo tee secrets/gemini_api_key >/dev/null && unset K && echo
sudo docker compose restart prod
```

## Deploy and verify

```bash
cd /opt/coverage-checker
sudo docker compose pull && sudo docker compose up -d prod
curl -s http://127.0.0.1:8094/health              # loopback check on the server
curl -s https://coverage.trifffling.com/health    # public: expect "status": "ok" and the latest main commit
```

After later merges to `main`, run the same `pull && up -d` to update.
