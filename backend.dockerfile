# Full build with real browser automation (job-board sign-in, Playwright searches, auto-apply).
# Run it with: docker compose up --build. The public demo API on Render uses api.dockerfile instead.
# docker-compose.public.yml runs this same image as the public site's auto-apply server.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    ENABLE_BROWSER_AUTOMATION=true \
    VIRTUAL_SCREENS=true

# A private virtual screen per user (Xvfb), shared with that user only through the API (x11vnc,
# loopback only), the noVNC client the web app's browser view loads, and Thai fonts so job pages
# render readably for the vision agent.
RUN apt-get update && apt-get install -y --no-install-recommends \
        xvfb x11vnc novnc \
        fonts-thai-tlwg fonts-liberation \
    && rm -rf /var/lib/apt/lists/*

# Browser policy: no file://, chrome:// pages or downloads in the windows users control.
# (Chrome for Testing, which Playwright installs, reads the first folder; the others are fallbacks.)
COPY docker/chromium-policy.json /etc/opt/chrome_for_testing/policies/managed/jobfinder.json
COPY docker/chromium-policy.json /etc/opt/chrome/policies/managed/jobfinder.json
COPY docker/chromium-policy.json /etc/chromium/policies/managed/jobfinder.json

WORKDIR /app

# Copy and install requirements first to leverage Docker caching
COPY requirements.txt requirements-automation.txt ./
RUN pip install --no-cache-dir -r requirements-automation.txt \
    && playwright install --with-deps chromium \
    && rm -rf /var/lib/apt/lists/*

# Copy the rest of the application
COPY . .
RUN sed -i 's/\r$//' docker/start.sh && chmod +x docker/start.sh

# 8000: API and web app (the browser view is part of it)
EXPOSE 8000

CMD ["./docker/start.sh"]
