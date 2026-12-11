FROM python:3.13-alpine
WORKDIR /app
COPY server.py save-sync.js ./
EXPOSE 8080
HEALTHCHECK --start-period=120s CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8080/api/save', timeout=3).close()"]
CMD ["python", "-u", "server.py"]
