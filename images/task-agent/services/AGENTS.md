
# Packages, database and browser

- No package registry answers. The packages of the lock files are in `/opt/deps`, and the build tools read them there, offline. If they are absent or of other lock files, run `task-deps use`.
- To add or update a package, write it in the manifest and commit. Do not make a lock file yourself. Then ask the user to approve the packages in the pipeline, and wait. After that, run `task-deps pull` and commit the lock files.
- For a test that needs PostgreSQL, run `task-postgres <command>`. The test finds the server in `PGHOST`, `PGPORT`, `PGUSER` and `DATABASE_URL`.
- For a test that needs a browser, start `$CHROME_BIN` headless, with the argument `--no-sandbox`.
- No container can start.
