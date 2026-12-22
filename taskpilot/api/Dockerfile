FROM python:3.11-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --retries 10 --timeout 300 -r requirements.txt
ARG APP_VERSION=v6
ENV APP_VERSION=${APP_VERSION}
COPY app.py .
EXPOSE 8000
CMD ["python", "app.py"]
