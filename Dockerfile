FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir /data && chown 10001:10001 /data && touch /data/.init
COPY app.py adaption.py gemini_web.py gemini_monitor.py quota.py provider_keys.py gemini_text.py index.html ./
RUN chmod 644 app.py adaption.py gemini_web.py gemini_monitor.py quota.py provider_keys.py gemini_text.py index.html
RUN mkdir -p /run/sg-web && chown 10001:10001 /run/sg-web && chmod 750 /run/sg-web
COPY --chmod=644 web_bootstrap.py /app/web_bootstrap.py
USER 10001:10001
ENV DB=/data/supergate.db PYTHONDONTWRITEBYTECODE=1
EXPOSE 4010
CMD ["uvicorn","app:app","--host","0.0.0.0","--port","4010","--no-access-log"]
