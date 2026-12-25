# One image for everything that runs our code: the API, the workers and the setup.

FROM python:3.12-slim-trixie AS build
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
RUN pip install --no-cache-dir --root-user-action ignore uv
WORKDIR /app
# The libraries change rarely, so they get a layer of their own that can be reused.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project --extra service
COPY engine engine
COPY service service
COPY cli cli
RUN uv sync --locked --no-dev --no-editable --extra service

FROM python:3.12-slim-trixie
# Without a shell or a home directory, and without any rights.
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin steg
# Nothing is ever installed in here, so there is no need for an installer and its holes.
RUN pip uninstall --yes --root-user-action ignore pip
COPY --from=build /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# There is one worker process for every core, so NumPy must not use several in each of them.
ENV OPENBLAS_NUM_THREADS=1
USER steg
WORKDIR /tmp
EXPOSE 8000
CMD ["uvicorn", "--factory", "service.api.app:create_app", "--host", "0.0.0.0", "--port", "8000"]
