FROM rust:1.89-bookworm AS ava1-build

WORKDIR /build
COPY tools/ava1-probe/Cargo.toml tools/ava1-probe/Cargo.lock ./
COPY tools/ava1-probe/src ./src
RUN CARGO_PROFILE_RELEASE_STRIP=symbols cargo build --locked --release

FROM python:3.11-slim

RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

ARG PIP_INDEX_URL=https://pypi.org/simple
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --index-url "${PIP_INDEX_URL}" -r /app/requirements.txt

COPY backend /app/backend
COPY frontend /app/frontend
COPY scripts/fetch_gta6_assets.py /app/scripts/fetch_gta6_assets.py
COPY --from=ava1-build /build/target/release/playvault-ava1-probe /usr/local/bin/
COPY tools/ava1-probe/LICENSE-ava1-MIT /usr/local/share/licenses/playvault/ava1-MIT

EXPOSE 19120

CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "19120"]
