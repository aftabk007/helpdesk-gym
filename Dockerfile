# Unit tests, task QC and a rollout shard. Python standard library only, no API key needed.
#   docker build -t helpdesk-gym .
#   docker run --rm helpdesk-gym                      # tests + QC
#   ./farm.sh 4 28000                                  # 4 locked-down containers, 28,000 episodes
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY hdgym ./hdgym
COPY tests ./tests

RUN useradd --create-home --uid 10001 runner
USER runner

CMD ["sh", "-c", "python -m unittest -q && python -m hdgym qc --out /tmp/qc > /dev/null && echo 'QC: all 7 fixed tasks pass every check'"]
