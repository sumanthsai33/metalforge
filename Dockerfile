FROM python:3.14-slim AS build
COPY requirements.txt .
# pip is removed from the venv once the dependencies are installed: nothing needs it at runtime.
RUN python -m venv /venv \
    && /venv/bin/pip install --no-cache-dir -r requirements.txt \
    && /venv/bin/pip uninstall -y pip

FROM python:3.14-slim
ENV PYTHONUNBUFFERED=1
# Upgrade only the packages with a known fixed HIGH CVE (the base image lags Debian's security
# updates), then remove pip, whose bundled libraries carry findings and are not used at runtime.
# Drop the --only-upgrade line once the base image ships openssl >= 3.5.10, libzstd1 deb13u1 and
# glibc 2.41-12+deb13u6 and shadow 1:4.17.5-0+deb13u1.
RUN apt-get update \
    && apt-get install -y --no-install-recommends --only-upgrade \
        openssl libssl3t64 openssl-provider-legacy libzstd1 libc6 libc-bin login.defs passwd \
    && python -m pip uninstall -y pip \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY --from=build /venv /venv
COPY app/ app/
# Migrations ship in the same image, so the migration Job runs exactly the code it was built with:
#   docker run <image> /venv/bin/alembic upgrade head
COPY alembic.ini .
# AWS RDS root CAs for ap-south-1, so clients can use sslmode=verify-full (certificate and host name).
COPY certs/rds-ap-south-1-bundle.pem certs/
COPY migrations/ migrations/
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --start-interval=1s CMD ["/venv/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"]
CMD ["/venv/bin/uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
