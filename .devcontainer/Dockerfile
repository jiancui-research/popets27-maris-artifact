# Stage 1: build MonPoly.
#
# MonPoly is not an opam package, so `opam install monpoly` fails with "No package
# named monpoly found". It is built from its git repository and pinned to the commit
# the paper's numbers were produced with. libmonpoly needs OCaml >= 4.13; the 4.14
# image matches the toolchain that produced the paper.
#
# Base images are pinned by digest, not tag: a tag can be re-pointed under you, and
# a reproducible build environment should not depend on when it was built.
FROM ocaml/opam:ubuntu-22.04-ocaml-4.14@sha256:1ec5fe562ad18c5067936d4f005409fd970b2a6f3876f9237fbdd2bdf93c3fa0 AS monpoly-builder

USER opam
ARG MONPOLY_REPO=https://bitbucket.org/jshs/monpoly.git
ARG MONPOLY_COMMIT=78b74d6c6f427ca391a1aa8d54d3a680abb30fd7
# The digest-pinned image carries a stale apt index; refresh it before opam installs system packages.
RUN sudo apt-get update \
 && eval $(opam env) && opam update \
 && opam pin add -y -n libmonpoly "git+${MONPOLY_REPO}#${MONPOLY_COMMIT}" \
 && opam pin add -y -n monpoly    "git+${MONPOLY_REPO}#${MONPOLY_COMMIT}" \
 && opam install -y monpoly

# Stage 2: Python runtime
FROM mcr.microsoft.com/devcontainers/python:3.11@sha256:d72636002e857ef8786cc7a19aee6e2806ec8c6f52ac45c98a35c343eb3c290b

# Copy monpoly binary from builder
COPY --from=monpoly-builder /home/opam/.opam/4.14/bin/monpoly /usr/local/bin/monpoly
RUN chmod +x /usr/local/bin/monpoly

# Node.js for the live rerun's optional subscription transport (Pi AI 1.5.0 needs >= 22.19).
COPY --from=node:22.19.0-bookworm-slim@sha256:4a4884e8a44826194dff92ba316264f392056cbe243dcc9fd3551e71cea02b90 /usr/local/bin/node /usr/local/bin/node
COPY --from=node:22.19.0-bookworm-slim@sha256:4a4884e8a44826194dff92ba316264f392056cbe243dcc9fd3551e71cea02b90 /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm

# Install uv
RUN curl -LsSf https://astral.sh/uv/0.11.0/install.sh | sh && \
    mkdir -p /home/vscode/.local/bin && \
    cp /root/.local/bin/uv /home/vscode/.local/bin/ && \
    cp /root/.local/bin/uvx /home/vscode/.local/bin/ && \
    chown -R vscode:vscode /home/vscode/.local
ENV PATH="/home/vscode/.local/bin:$PATH"

WORKDIR /workspaces/maris-artifact

# Keep the container's Linux virtual environment out of host-mounted checkouts.
RUN mkdir -p /opt/venv && chown vscode:vscode /opt/venv

# Environment
ENV MONPOLY_PATH=/usr/local/bin/monpoly
ENV UV_PROJECT_ENVIRONMENT=/opt/venv
