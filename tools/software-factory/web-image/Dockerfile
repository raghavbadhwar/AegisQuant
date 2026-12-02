# Operator supplies an approved digest for the official v1.64.1-noble Playwright image.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
WORKDIR /opt/desk
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund && ln -s "$(command -v node)" /opt/desk/node
COPY run.mjs smoke.spec.ts ./
USER 65534:65534
ENTRYPOINT ["/opt/desk/node", "/opt/desk/run.mjs"]
