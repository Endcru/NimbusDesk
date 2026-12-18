FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY nimbus nimbus
COPY conf conf
COPY data data
COPY prompts prompts
COPY tests tests
COPY tools/validate_data.py tools/validate_data.py

EXPOSE 8000
CMD ["python", "-m", "nimbus.serve"]
