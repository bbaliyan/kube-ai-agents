# The smallest GitLab that serves the API, Git over HTTP and the CI. It lives for one test run.
# TLS ends before this GitLab, so the issuer of the ID tokens is https and the port is http.
external_url 'https://gitlab.example.test'
nginx['listen_port'] = 80
nginx['listen_https'] = false
letsencrypt['enable'] = false

prometheus_monitoring['enable'] = false
registry['enable'] = false
gitlab_pages['enable'] = false
gitlab_kas['enable'] = false
gitlab_rails['gitlab_kas_enabled'] = false
gitlab_rails['usage_ping_enabled'] = false
gitlab_rails['smtp_enable'] = false
gitlab_rails['gitlab_email_enabled'] = false
logrotate['enable'] = false

# A new GitLab has no cache to clear, and each clearing boots Rails.
gitlab_rails['rake_cache_clear'] = false

# A commit makes GitLab call its own API, so parallel commits need more threads than there are commits.
puma['worker_processes'] = 0
puma['min_threads'] = 16
puma['max_threads'] = 16
sidekiq['concurrency'] = 10
postgresql['shared_buffers'] = '128MB'
gitlab_rails['env'] = { 'MALLOC_CONF' => 'dirty_decay_ms:1000,muzzy_decay_ms:1000' }
