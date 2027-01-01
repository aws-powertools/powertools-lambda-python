# Local docs preview with Zensical (see `make docs-local-docker`)
# python:3.12-slim
FROM python@sha256:df4a11766eb1fc814c2c6ee97f40f2b1344721187b8ba625cd4339577823c1c3
# pip-compile --generate-hashes --output-file=requirements.txt requirements.in
COPY requirements.txt /tmp/
RUN pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt
# Same UID as the typical host user, so files written to the mounted volume are not owned by root
RUN useradd --uid 1000 --create-home docs
USER docs
WORKDIR /docs
EXPOSE 8000
ENTRYPOINT ["zensical"]
CMD ["serve", "--dev-addr", "0.0.0.0:8000"]
