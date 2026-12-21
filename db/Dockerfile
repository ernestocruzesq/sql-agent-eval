# syntax=docker/dockerfile:1.6
# PostgreSQL with Microsoft's AdventureWorks sample database.
# Every download is pinned by checksum, so the build is reproducible.

FROM ruby:3.3-slim AS csv
RUN apt-get update && apt-get install -y --no-install-recommends unzip
WORKDIR /data
ADD --checksum=sha256:58962e94ea386ef7cd3d8a08211bfd42a79d9b81bdd68fd4b6b0051de6c5bd42 \
    https://github.com/microsoft/sql-server-samples/releases/download/adventureworks/AdventureWorks-oltp-install-script.zip aw.zip
# Postgres port by Lorin Thwaits (MIT): https://github.com/lorint/AdventureWorks-for-Postgres
ADD --checksum=sha256:27f71c99365aa5f44dba5d3b7ca092a654fcf50e6931c4dbe96ba2a13f8b7e0e \
    https://raw.githubusercontent.com/lorint/AdventureWorks-for-Postgres/b474991f0df1c4bf55ca4735eb0254ca0709eed2/install.sql install.sql
ADD --checksum=sha256:f9c2575c21f1fc68ac9af655cb47d59ffbc1a85c1ae1b75312bb29994defa2b2 \
    https://raw.githubusercontent.com/lorint/AdventureWorks-for-Postgres/b474991f0df1c4bf55ca4735eb0254ca0709eed2/update_csvs.rb update_csvs.rb
RUN unzip -q aw.zip && rm aw.zip && ruby update_csvs.rb && chmod -R a+rX .

FROM postgres:16
COPY --from=csv /data /data
COPY init/ /docker-entrypoint-initdb.d/
