FROM python:3.12-slim

WORKDIR /app
RUN pip install --no-cache-dir "boto3>=1.34"

COPY backend/src /app/backend/src
COPY backend/local_server.py /app/backend/local_server.py

EXPOSE 8402
CMD ["python", "/app/backend/local_server.py", "--host", "0.0.0.0", "--port", "8402"]
