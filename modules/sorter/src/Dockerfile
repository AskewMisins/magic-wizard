FROM python:3.12-slim-bookworm
RUN pip install --no-cache-dir "guessit==3.*"
WORKDIR /app
COPY sorter.py /app/
CMD ["python", "-u", "sorter.py"]
