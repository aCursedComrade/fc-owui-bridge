# fc-owui-bridge - single stage, Python 3.12 slim (spec 9).
FROM docker.io/library/python:3.12-slim

WORKDIR /srv/fc-owui-bridge

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# Non-root user.
RUN useradd --create-home --uid 10001 bridge && chown -R bridge:bridge /srv/fc-owui-bridge
USER bridge

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
