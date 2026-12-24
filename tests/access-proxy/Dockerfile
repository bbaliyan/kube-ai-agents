# The servers behind the proxy in tests/access-proxy/run.sh. A test fixture, never published.
FROM python:3.14-alpine@sha256:9d944bbbe74e157fd2489f44c5217fdf29c5edde90a11f1a99626570ae0ce193
RUN apk add --no-cache git git-daemon
COPY server.py /server.py
CMD ["python3", "-u", "/server.py"]
