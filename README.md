# phsar

[![Backend Lint](https://github.com/Priapos1004/phsar/actions/workflows/backend-lint.yml/badge.svg?branch=main)](https://github.com/Priapos1004/phsar/actions/workflows/backend-lint.yml)
[![Backend Tests](https://github.com/Priapos1004/phsar/actions/workflows/backend-test.yml/badge.svg?branch=main)](https://github.com/Priapos1004/phsar/actions/workflows/backend-test.yml)
[![Frontend Check](https://github.com/Priapos1004/phsar/actions/workflows/frontend-check.yml/badge.svg?branch=main)](https://github.com/Priapos1004/phsar/actions/workflows/frontend-check.yml)

Repository for Code of phsar website + backend.

## Setup environment

### Create a virtual environment

With [uv](https://docs.astral.sh/uv/), from the repository root. Linux or Apple Silicon
macOS — the pinned torch publishes no Intel-macOS wheel:

```
uv venv --python 3.12
source .venv/bin/activate
```

### Install necessary libraries in environment

Run one of these in the `phsar/` folder, where `pyproject.toml` carries the settings uv
needs to read the locks, and again whenever a lock changes:

```
# the app
uv pip sync requirements-torch.txt requirements.txt
# the app, its tests and the linter
uv pip sync requirements-torch.txt requirements.txt requirements-dev.txt
```

Each brings the environment to exactly the locked tree, hashes checked, and removes
anything else, so name the torch lock whenever you name the runtime one
(`requirements-torch.in` says why). How the locks are made is in `requirements.in`'s header.

## Setup local database (recommended way)

First, use [docker](https://www.docker.com/get-started/) to create a database without the need to install [postgresql](https://www.postgresql.org). From the repository root, build the image production runs, then start it:

```
docker build -t phsar-db phsar/db
docker run --name anime-postgres \
  -e POSTGRES_USER=animeuser \
  -e POSTGRES_PASSWORD=animepass \
  -e POSTGRES_DB=anime_db \
  -v pgdata:/var/lib/postgresql/data \
  -p 5432:5432 \
  -d phsar-db
```

*Change `animeuser` and `animepass`*

Second, you can connect to the postgresql database using [pgadmin4](https://www.pgadmin.org):

- host: localhost
- username: animeuser
- password: animepass

Or directly use python with the library [SQLAlchemy](https://www.sqlalchemy.org).

### Remove local setup

Clean up docker *(database + volume)*:

```
docker rm -f anime-postgres
docker volume rm pgdata
```

## Start with the Webapp

Go into the [phsar](phsar/README.md) folder and follow the instructions of the README file.
