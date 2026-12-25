# One image for everything that runs our code: the API, the workers and the setup.

FROM astral/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app
# The libraries change rarely, so they get a layer of their own that can be reused.
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-dev --no-install-project --extra service
COPY engine engine
COPY service service
COPY cli cli
RUN uv sync --locked --no-dev --no-editable --extra service

FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
# Without a shell or a home directory, and without any rights.
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin steg
# Nothing is ever installed in here, so there is no need for an installer and its holes.
RUN pip uninstall --yes --root-user-action ignore pip
COPY --from=build /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# There is one worker process for every core, so NumPy must not use several in each of them.
ENV OPENBLAS_NUM_THREADS=1
LABEL org.opencontainers.image.source=https://github.com/sashank3201/steganography
USER steg
WORKDIR /tmp
EXPOSE 8000
CMD ["uvicorn", "--factory", "service.api.app:create_app", "--host", "0.0.0.0", "--port", "8000"]
