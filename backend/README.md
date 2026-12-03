# muenster-update database management, data import, and API

Based on [Django](https://www.djangoproject.com/), [Django REST
framework](https://www.django-rest-framework.org/), and
[Scrapy](https://scrapy.org/).

## Development setup for backend

All following commands are to be executed from the `backend` directory.

### 1. Setup Python with uv

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/).
2. Install all dependencies, including development tools: `uv sync`

   uv reads the required Python version from `pyproject.toml`, installs a
   matching interpreter if necessary, and creates `.venv`. Run Python and
   other tools through uv, for example `uv run ./manage.py --help`. There is
   no need to activate the virtual environment manually.

### 2. Initialize Database

1. Configure environmental variables, based on example:

    ```bash
    cp .env.example .env
    ```

   Optionally, these variables and credentials can be changed. But development will work without any change, too.
2. Start a PostgreSQL database and create a database matching the `DB_*` values in `.env`.
3. Migrate your database: `uv run ./manage.py migrate`
4. Crawl events and store them in the database: `uv run ./manage.py crawl [crawler_name]`
5. Start the API: `uv run ./manage.py runserver 0.0.0.0:8000`

## General information

### Database schema

The database schema is managed via Django. If you need to alter it, just add a
new model in `events/models.py` (or edit an existing one) and run `uv run
./manage.py makemigrations` to create a new migration.

### Naming Convention

Whenever you need to name a property, try to use the name that is used in <https://schema.org/> e.g. for events take a look at: <https://schema.org/Event>

### Dependency management

This project uses [uv](https://docs.astral.sh/uv/) to make sure all deployments use exactly the same dependency versions. Dependencies are declared in `pyproject.toml`, development tools live in the `dev` dependency group, and the resolved versions are locked in `uv.lock`.

To add a new dependency for production use:

```bash
uv add <package>
```

To add a development tool:

```bash
uv add --dev <package>
```

Both commands update `pyproject.toml`, `uv.lock`, and the local environment. Run
`uv sync` after pulling changes.

To upgrade all dependencies, run `uv lock --upgrade` followed by `uv sync`. The
optional flag `--upgrade-package <name>` will upgrade only the requested
package.

### Linting and formatting

The project uses [Ruff](https://docs.astral.sh/ruff/) for linting and
formatting:

```bash
uv run ruff check
uv run ruff format --check
```

Use `uv run ruff check --fix` and `uv run ruff format` to apply fixes. Ruff is
configured in `pyproject.toml`.

### Git hooks

Install the hooks once with `prek install` (or `pre-commit install` if using
pre-commit directly). The hooks run Ruff, Ruff format, ty, and `uv-lock` before
committing.

### Type checking

The project uses [ty](https://docs.astral.sh/ty/) for type checking:

```bash
uv run ty check
```

Existing type errors are recorded in `ty-baseline.json` so CI only fails on new
regressions. After fixing errors, refresh the baseline with:

```bash
uv run ty check --update-baseline
```

## Troubleshooting

### Backend has trouble connecting to the database

Check that PostgreSQL is running and that the `DB_*` values in `.env` match your database. If PostgreSQL runs in Docker, inspect it with:

```bash
docker ps
docker exec -it <container> bash
env
```

If you changed the credentials in `.env`, recreate the database with the matching credentials.
