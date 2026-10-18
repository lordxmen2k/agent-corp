FROM python:3.12-slim

WORKDIR /app

COPY agentkernel /app/agentkernel
COPY company-image /app

# v0.8.19: explicitly copy the role_cards YAMLs into the installed
# package dir. Setuptools' `packages.find` only includes `*.py` by
# default, so even with [tool.setuptools.package-data] declarations
# pip installed the package without the YAMLs in the production
# image (the catalog loader silently returned an empty worker roster,
# which is what broke every COO dispatch downstream). This is the
# belt-and-suspenders copy that always ships.
ARG PKG_DIR=/usr/local/lib/python3.12/site-packages/agentkernel
RUN mkdir -p $PKG_DIR/role_cards && \
    cp /app/agentkernel/agentkernel/role_cards/*.yaml $PKG_DIR/role_cards/ && \
    ls -la $PKG_DIR/role_cards/

RUN pip install --no-cache-dir /app/agentkernel && \
    pip install --no-cache-dir -e /app

EXPOSE 7000

CMD ["python", "-m", "app.main"]
