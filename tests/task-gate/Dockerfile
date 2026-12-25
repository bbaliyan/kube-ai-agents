# The browser and the stand-ins of the test tests/task-gate. The browser comes with the version of playwright-core.
FROM node:24.23.0-trixie-slim@sha256:83079001d4ca6bf276035aa1c7b819b9542fc87a858a4fdc52ccc014bbf92143
WORKDIR /test
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts && npx playwright-core install --with-deps --only-shell chromium && apt-get install -y --no-install-recommends openssl && rm -rf /var/lib/apt/lists/*
COPY *.mjs *.proto ./
CMD ["node", "test.mjs"]
