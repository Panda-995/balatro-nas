FROM python:3.13-alpine
WORKDIR /app
COPY server.py save-sync.js ./
USER 1000:1000
EXPOSE 8080
CMD ["python", "-u", "server.py"]
